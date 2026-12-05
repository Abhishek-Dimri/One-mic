"""
OneMic Studio - Core Audio Mixing Engine
Captures real microphone, captures per-process application audio via WASAPI Process Loopback,
and mixes them in real-time into VB-Audio Virtual Cable using non-blocking callbacks.
"""

import threading
import numpy as np
import sounddevice as sd
import pyaudiowpatch as pyaudio
import proctap


class RingBuffer:
    """Thread-safe circular audio buffer with fixed low maximum latency."""

    def __init__(self, capacity=3840, channels=2):
        self.capacity = capacity
        self.channels = channels
        self.buffer = np.zeros((capacity, channels), dtype=np.float32)
        self.read_ptr = 0
        self.write_ptr = 0
        self.available = 0
        self.lock = threading.Lock()

    def clear(self):
        with self.lock:
            self.read_ptr = 0
            self.write_ptr = 0
            self.available = 0

    def write(self, data: np.ndarray):
        n = len(data)
        if n == 0:
            return
        with self.lock:
            if n >= self.capacity:
                data = data[-self.capacity:]
                n = self.capacity
                self.read_ptr = 0
                self.write_ptr = 0
                self.available = 0

            if self.available + n > self.capacity:
                drop = (self.available + n) - self.capacity
                self.read_ptr = (self.read_ptr + drop) % self.capacity
                self.available -= drop

            end = self.write_ptr + n
            if end <= self.capacity:
                self.buffer[self.write_ptr:end] = data
            else:
                part1 = self.capacity - self.write_ptr
                self.buffer[self.write_ptr:] = data[:part1]
                self.buffer[:n - part1] = data[part1:]
            self.write_ptr = (self.write_ptr + n) % self.capacity
            self.available += n

    def read(self, n: int) -> np.ndarray:
        out = np.zeros((n, self.channels), dtype=np.float32)
        with self.lock:
            to_read = min(n, self.available)
            if to_read > 0:
                end = self.read_ptr + to_read
                if end <= self.capacity:
                    out[:to_read] = self.buffer[self.read_ptr:end]
                else:
                    part1 = self.capacity - self.read_ptr
                    out[:part1] = self.buffer[self.read_ptr:]
                    out[part1:to_read] = self.buffer[:to_read - part1]
                self.read_ptr = (self.read_ptr + to_read) % self.capacity
                self.available -= to_read
        return out


class AudioEngine:
    def __init__(self, sample_rate=48000, block_size=480):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.is_running = False

        # Device indices
        self.mic_device_index = None
        self.cable_device_index = None
        self.monitor_device_index = None

        # Low-latency ring buffers (~80ms cap)
        self.mic_buffer = RingBuffer(capacity=3840, channels=2)
        self.desktop_buffer = RingBuffer(capacity=3840, channels=2)
        self.monitor_buffer = RingBuffer(capacity=3840, channels=2)
        self.self_listen_buffer = RingBuffer(capacity=3840, channels=2)

        self.app_buffers = {}    # pid -> RingBuffer
        self.app_captures = {}   # pid -> ProcessAudioCapture
        self.app_volumes = {}    # pid -> float
        self.app_groups = {}     # pid -> group_key ('discord', 'chrome', etc.)
        self.group_volumes = {}  # group_key -> float

        # Controls
        self.mic_volume = 1.0
        self.mic_muted = False
        self.desktop_volume = 0.7
        self.desktop_enabled = False
        self.monitor_enabled = False      # Listen to full output (mic + apps)
        self.listen_self_enabled = False  # Listen to myself only (mic sidetone)

        # Live VU Meter levels (0.0 to 1.0)
        self.mic_level = 0.0
        self.output_level = 0.0

        # Audio streams
        self.mic_stream = None
        self.cable_stream = None
        self.monitor_stream = None
        self.desktop_pa = None
        self.desktop_stream = None

        # Locks
        self.lock = threading.Lock()
        self.monitor_lock = threading.Lock()
        self.desktop_lock = threading.Lock()

    @staticmethod
    def _wasapi_hostapi_index():
        try:
            for idx, api in enumerate(sd.query_hostapis()):
                if 'WASAPI' in api['name'].upper():
                    return idx
        except Exception:
            pass
        return 2

    def find_devices(self):
        """Auto-detect real microphone, CABLE Input, and monitor headphones (preferring WASAPI)."""
        devices = sd.query_devices()
        wasapi_idx = self._wasapi_hostapi_index()
        default_in = sd.default.device[0]
        default_out = sd.default.device[1]

        # Selected / Default Mic
        if self.mic_device_index is None or self.mic_device_index >= len(devices):
            def_name = devices[default_in]['name'].split('(')[0].strip() if default_in >= 0 else ''
            wasapi_in = None
            if def_name:
                for i, d in enumerate(devices):
                    if def_name.lower() in d['name'].lower() and d['hostapi'] == wasapi_idx and d['max_input_channels'] > 0:
                        wasapi_in = i
                        break
            self.mic_device_index = wasapi_in if wasapi_in is not None else default_in

        # Target virtual cable (CABLE Input)
        cable_idx = None
        for api_pref in [wasapi_idx, 1, 0]:
            for i, d in enumerate(devices):
                if 'CABLE Input' in d['name'] and d['hostapi'] == api_pref and d['max_output_channels'] > 0:
                    cable_idx = i
                    break
            if cable_idx is not None:
                break
        self.cable_device_index = cable_idx

        # Monitor device (Headphones - prefer WASAPI)
        mon_idx = None
        if default_out >= 0 and default_out < len(devices):
            out_name = devices[default_out]['name'].split('(')[0].strip()
            for i, d in enumerate(devices):
                if out_name.lower() in d['name'].lower() and d['hostapi'] == wasapi_idx and d['max_output_channels'] > 0:
                    mon_idx = i
                    break
        self.monitor_device_index = mon_idx if mon_idx is not None else default_out

        return {
            'mic': devices[self.mic_device_index]['name'] if self.mic_device_index is not None and self.mic_device_index >= 0 else 'None',
            'cable': devices[self.cable_device_index]['name'] if self.cable_device_index is not None else 'None',
            'monitor': devices[self.monitor_device_index]['name'] if self.monitor_device_index is not None and self.monitor_device_index >= 0 else 'None',
        }

    def _is_wasapi_device(self, dev_idx):
        try:
            devices = sd.query_devices()
            return devices[dev_idx]['hostapi'] == self._wasapi_hostapi_index()
        except Exception:
            return False

    def _mic_callback(self, indata, frames, time_info, status):
        """Callback from real microphone."""
        if self.mic_muted:
            self.mic_level = 0.0
            return

        if indata.shape[1] == 1:
            stereo = np.repeat(indata, 2, axis=1)
        else:
            stereo = indata[:, :2].copy()

        # Apply mic gain right away so both output and "Listen Myself" match
        if self.mic_volume != 1.0:
            stereo *= self.mic_volume

        self.mic_buffer.write(stereo)

        if self.listen_self_enabled and not self.monitor_enabled:
            self.self_listen_buffer.write(stereo)

        rms = float(np.sqrt(np.mean(stereo ** 2)))
        self.mic_level = self.mic_level * 0.4 + min(1.0, rms * 5.0) * 0.6

    def _cable_callback(self, outdata, frames, time_info, status):
        """Non-blocking real-time PortAudio output callback to CABLE Input."""
        if not self.is_running:
            outdata.fill(0)
            return

        if self.mic_muted:
            mixed = np.zeros((frames, 2), dtype=np.float32)
        else:
            mixed = self.mic_buffer.read(frames)

        # Snapshot active app buffers under microsecond lock
        with self.lock:
            items = [
                (buf, self.group_volumes.get(self.app_groups.get(pid), self.app_volumes.get(pid, 0.8)))
                for pid, buf in self.app_buffers.items()
            ]
            desk_on = self.desktop_enabled
            desk_vol = self.desktop_volume

        for buf, vol in items:
            if vol > 0.001:
                mixed += buf.read(frames) * vol
            else:
                buf.read(frames)

        if desk_on:
            mixed += self.desktop_buffer.read(frames) * desk_vol

        # Studio-grade soft-limiting (tanh curve) to prevent clipping
        peak = float(np.max(np.abs(mixed)))
        if peak > 0.95:
            mixed = np.tanh(mixed) * 0.98

        outdata[:] = mixed

        if self.monitor_enabled:
            self.monitor_buffer.write(mixed)

        out_rms = float(np.sqrt(np.mean(mixed ** 2)))
        self.output_level = self.output_level * 0.4 + min(1.0, out_rms * 4.0) * 0.6

    def _monitor_callback(self, outdata, frames, time_info, status):
        """Non-blocking headphone monitor callback for Listen Myself / Listen Full Output."""
        if not self.is_running:
            outdata.fill(0)
            return

        if self.monitor_enabled:
            outdata[:] = self.monitor_buffer.read(frames)
        elif self.listen_self_enabled:
            outdata[:] = self.self_listen_buffer.read(frames)
        else:
            outdata.fill(0)

    def _app_callback_factory(self, pid):
        """Create callback for a specific process audio capture."""
        def callback(data, *args):
            buf = self.app_buffers.get(pid)
            if buf is not None and data:
                arr = np.frombuffer(data, dtype=np.float32).reshape(-1, 2)
                buf.write(arr)
        return callback

    def _desktop_callback(self, in_data, frame_count, time_info, status):
        """Callback from PyAudioWPatch master desktop loopback."""
        if self.desktop_enabled and in_data:
            arr = np.frombuffer(in_data, dtype=np.float32).reshape(-1, 2)
            self.desktop_buffer.write(arr)
        return (None, pyaudio.paContinue)

    def start(self):
        """Start the audio engine."""
        if self.is_running:
            return

        self.find_devices()
        if self.cable_device_index is None:
            raise RuntimeError("VB-Audio Virtual Cable (CABLE Input) was not found! Please ensure it is installed.")

        self.mic_buffer.clear()
        self.desktop_buffer.clear()
        self.monitor_buffer.clear()
        self.self_listen_buffer.clear()

        # Open Microphone Input Stream
        mic_extra = sd.WasapiSettings(auto_convert=True) if self._is_wasapi_device(self.mic_device_index) else None
        try:
            self.mic_stream = sd.InputStream(
                device=self.mic_device_index,
                channels=2,
                samplerate=self.sample_rate,
                blocksize=self.block_size,
                extra_settings=mic_extra,
                callback=self._mic_callback
            )
            self.mic_stream.start()
        except Exception:
            self.mic_stream = sd.InputStream(
                device=self.mic_device_index,
                channels=1,
                samplerate=self.sample_rate,
                blocksize=self.block_size,
                extra_settings=mic_extra,
                callback=self._mic_callback
            )
            self.mic_stream.start()

        # Open Non-Blocking Callback Output Stream to CABLE Input
        self.is_running = True
        cable_extra = sd.WasapiSettings(auto_convert=True) if self._is_wasapi_device(self.cable_device_index) else None
        self.cable_stream = sd.OutputStream(
            device=self.cable_device_index,
            channels=2,
            samplerate=self.sample_rate,
            blocksize=self.block_size,
            extra_settings=cable_extra,
            callback=self._cable_callback
        )
        self.cable_stream.start()

        # If either monitor mode was already requested, open monitor stream
        if self.monitor_enabled or self.listen_self_enabled:
            self._ensure_monitor_stream()

    def restart_mic(self, new_device_index: int):
        """Hot-swap the microphone input device without stopping Virtual Cable or apps."""
        old_stream = self.mic_stream
        self.mic_stream = None
        if old_stream is not None:
            try:
                old_stream.stop()
                old_stream.close()
            except Exception:
                pass

        self.mic_device_index = new_device_index
        self.mic_buffer.clear()

        if not self.is_running:
            return

        mic_extra = sd.WasapiSettings(auto_convert=True) if self._is_wasapi_device(self.mic_device_index) else None
        try:
            self.mic_stream = sd.InputStream(
                device=self.mic_device_index,
                channels=2,
                samplerate=self.sample_rate,
                blocksize=self.block_size,
                extra_settings=mic_extra,
                callback=self._mic_callback
            )
            self.mic_stream.start()
        except Exception:
            self.mic_stream = sd.InputStream(
                device=self.mic_device_index,
                channels=1,
                samplerate=self.sample_rate,
                blocksize=self.block_size,
                extra_settings=mic_extra,
                callback=self._mic_callback
            )
            self.mic_stream.start()

    def attach_app(self, pid: int, volume=0.8, group_key=None):
        """Start capturing audio from a target process (safe to call from background thread)."""
        with self.lock:
            if pid in self.app_captures:
                self.app_volumes[pid] = volume
                if group_key:
                    self.app_groups[pid] = group_key
                    self.group_volumes[group_key] = volume
                return True

        # Initialize ProcessAudioCapture OUTSIDE self.lock so real-time audio never stutters
        try:
            buf = RingBuffer(capacity=3840, channels=2)
            cb = self._app_callback_factory(pid)
            cap = proctap.ProcessAudioCapture(pid, on_data=cb)
            with self.lock:
                if not self.is_running:
                    cap.close()
                    return False
                self.app_buffers[pid] = buf
                self.app_captures[pid] = cap
                self.app_volumes[pid] = volume
                if group_key:
                    self.app_groups[pid] = group_key
                    self.group_volumes[group_key] = volume
            cap.start()
            return True
        except Exception as e:
            print(f"Error capturing PID {pid}: {e}")
            with self.lock:
                self.app_buffers.pop(pid, None)
                self.app_captures.pop(pid, None)
                self.app_volumes.pop(pid, None)
                self.app_groups.pop(pid, None)
            return False

    def detach_app(self, pid: int):
        """Stop capturing audio from a target process."""
        with self.lock:
            cap = self.app_captures.pop(pid, None)
            self.app_buffers.pop(pid, None)
            self.app_volumes.pop(pid, None)
            self.app_groups.pop(pid, None)
        if cap:
            try:
                cap.stop()
                cap.close()
            except Exception:
                pass

    def detach_group(self, group_key: str):
        """Detach all processes belonging to a group key (e.g., 'chrome' or 'discord')."""
        with self.lock:
            pids = [pid for pid, gk in self.app_groups.items() if gk == group_key]
        for pid in pids:
            self.detach_app(pid)

    def get_group_pids(self, group_key: str):
        with self.lock:
            return [pid for pid, gk in self.app_groups.items() if gk == group_key]

    def is_app_attached(self, pid: int) -> bool:
        with self.lock:
            return pid in self.app_captures

    def set_group_volume(self, group_key: str, volume: float):
        vol = max(0.0, min(2.0, volume))
        with self.lock:
            self.group_volumes[group_key] = vol
            for pid, gk in self.app_groups.items():
                if gk == group_key:
                    self.app_volumes[pid] = vol

    def set_app_volume(self, pid: int, volume: float):
        vol = max(0.0, min(2.0, volume))
        with self.lock:
            self.app_volumes[pid] = vol

    def toggle_desktop(self, enabled: bool, volume=0.7):
        """Toggle master desktop loopback capture."""
        self.desktop_volume = volume
        with self.desktop_lock:
            if enabled == self.desktop_enabled:
                return True

            if enabled:
                try:
                    self.desktop_buffer.clear()
                    self.desktop_pa = pyaudio.PyAudio()
                    loopback_dev = None
                    for dev in self.desktop_pa.get_loopback_device_info_generator():
                        if 'Headphone' in dev['name'] or 'Speaker' in dev['name']:
                            loopback_dev = dev
                            break
                    if not loopback_dev:
                        for dev in self.desktop_pa.get_loopback_device_info_generator():
                            loopback_dev = dev
                            break

                    if loopback_dev:
                        self.desktop_stream = self.desktop_pa.open(
                            format=pyaudio.paFloat32,
                            channels=2,
                            rate=self.sample_rate,
                            input=True,
                            input_device_index=loopback_dev['index'],
                            frames_per_buffer=self.block_size,
                            stream_callback=self._desktop_callback
                        )
                        self.desktop_stream.start_stream()
                        self.desktop_enabled = True
                        return True
                    return False
                except Exception as e:
                    print(f"Failed to start desktop loopback: {e}")
                    self.desktop_enabled = False
                    return False
            else:
                self.desktop_enabled = False
                stream = self.desktop_stream
                pa = self.desktop_pa
                self.desktop_stream = None
                self.desktop_pa = None
                if stream:
                    try:
                        stream.stop_stream()
                        stream.close()
                    except Exception:
                        pass
                if pa:
                    try:
                        pa.terminate()
                    except Exception:
                        pass
                return True

    def _ensure_monitor_stream(self):
        with self.monitor_lock:
            need_stream = (self.monitor_enabled or self.listen_self_enabled) and self.is_running
            if need_stream and self.monitor_stream is None:
                try:
                    self.monitor_buffer.clear()
                    self.self_listen_buffer.clear()
                    mon_extra = sd.WasapiSettings(auto_convert=True) if self._is_wasapi_device(self.monitor_device_index) else None
                    self.monitor_stream = sd.OutputStream(
                        device=self.monitor_device_index,
                        channels=2,
                        samplerate=self.sample_rate,
                        blocksize=self.block_size,
                        extra_settings=mon_extra,
                        callback=self._monitor_callback
                    )
                    self.monitor_stream.start()
                except Exception as e:
                    print(f"Failed to start monitor stream: {e}")
                    self.monitor_enabled = False
                    self.listen_self_enabled = False
                    self.monitor_stream = None
            elif not need_stream and self.monitor_stream is not None:
                stream = self.monitor_stream
                self.monitor_stream = None
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

    def toggle_monitor(self, enabled: bool):
        """Toggle listening to the full mixed output (mic + apps) in headphones."""
        self.monitor_enabled = enabled
        if enabled:
            self.monitor_buffer.clear()
        self._ensure_monitor_stream()

    def toggle_listen_self(self, enabled: bool):
        """Toggle listening to your own microphone only (sidetone test) in headphones."""
        self.listen_self_enabled = enabled
        if enabled:
            self.self_listen_buffer.clear()
        self._ensure_monitor_stream()

    def set_mic_volume(self, volume: float):
        self.mic_volume = max(0.0, min(2.0, volume))

    def set_mic_muted(self, muted: bool):
        self.mic_muted = muted

    def stop(self):
        """Shut down the entire engine cleanly and quickly."""
        self.is_running = False
        self.monitor_enabled = False
        self.listen_self_enabled = False

        # Stop callback streams first (non-blocking, takes ~10ms)
        for attr in ('monitor_stream', 'cable_stream', 'mic_stream'):
            stream = getattr(self, attr, None)
            setattr(self, attr, None)
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

        # Stop all process captures outside lock
        with self.lock:
            caps = list(self.app_captures.values())
            self.app_captures.clear()
            self.app_buffers.clear()
            self.app_volumes.clear()
            self.app_groups.clear()

        for cap in caps:
            try:
                cap.stop()
                cap.close()
            except Exception:
                pass

        # Stop desktop loopback
        self.toggle_desktop(False)
