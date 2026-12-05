# 🎙️ OneMic Studio

**1-Click Per-App Audio & Microphone Mixer for Windows**

OneMic Studio lets you selectively mix audio from individual applications—such as **Discord Voice Chat**, **Google Chrome tabs/music**, **Spotify**, or **games**—directly into your microphone feed in real time. Built for gamers and streamers who want friends in Discord or background music audible in in-game voice chat (e.g., Valorant, CS2, Apex) without complicated Voicemeeter routing or system-wide audio echo.

---

## ✨ Features

- **1-Click Per-App Audio Routing:** Uses Windows WASAPI Process Loopback (`VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK`) to isolate and mix specific apps without capturing unwanted system sounds.
- **Dedicated Quick Toggles:**
  - **Discord Voice Chat** — Share your Discord call with in-game teammates.
  - **Google Chrome (Tabs / Music)** — Share YouTube, Spotify Web, or browser audio directly into your mic.
  - **Master Desktop Audio** — Optional full system audio loopback toggle.
  - **Other Active Audio Apps** — Auto-detects other running audio applications (games, media players, browsers).
- **Per-Source Volume Controls & Soft Limiter:** Independent volume sliders for your microphone and each shared audio source, protected by a `tanh` soft-limiter to prevent clipping.
- **Built-In Headphone Monitoring:**
  - **Listen Myself (Confirm Mic):** Hear only your own microphone in your headphones (without app echo) to verify mic clarity and gain.
  - **Listen Full Output (Mic + Apps):** Preview the exact combined stream sent to your teammates.
- **Non-Blocking Low-Latency Engine:** Lock-free PortAudio callbacks and background process scanning keep the UI responsive with instant close support.

---

## 📋 System Requirements

- **OS:** Windows 10 (Build 20438 / Version 20H1 or later) or **Windows 11** *(required for WASAPI per-process loopback)*
- **Python:** Python 3.10 or newer (64-bit recommended)
- **Virtual Audio Driver:** [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) (free)

---

## 🛠️ Setup on a New System

### Step 1: Install Prerequisites
1. **Install Python 3.10+**: Download from [python.org](https://www.python.org/downloads/) and check **"Add Python to PATH"** during installation.
2. **Install VB-Audio Virtual Cable**:
   - Download **VBCABLE_Driver_Pack** from [vb-audio.com/Cable](https://vb-audio.com/Cable/).
   - Extract the ZIP, right-click `VBCABLE_Setup_x64.exe` ➔ **Run as administrator** ➔ **Install Driver**.
   - **Reboot Windows** after installing the driver.
   - *(Tip: After rebooting, verify in Windows Sound Settings that your default playback/speaker device is still your normal headphones, NOT `CABLE Input`.)*

### Step 2: Clone & Install OneMic Studio
Open Command Prompt or PowerShell and run:

```bash
git clone https://github.com/Abhishek-Dimri/One-mic.git
cd One-mic
```

Then either run the automated setup script:
- Double-click **`setup.bat`** (installs dependencies, verifies Virtual Cable, and creates a `OneMic` shortcut on your Desktop)

**OR** install manually via terminal:
```bash
pip install -r requirements.txt
powershell -ExecutionPolicy Bypass -File create_shortcut.ps1
```

### Step 3: One-Time App Configuration (No-Echo Setup)

1. **In your Game (e.g., Valorant / CS2 / Overwatch):**
   - Open **Settings ➔ Audio ➔ Voice Chat**.
   - Set **Input Device (Microphone)** to: **`CABLE Output (VB-Audio Virtual Cable)`**.
   - Keep **Output Device** on your **Headphones / Default**.

2. **In Discord:**
   - Open **User Settings ➔ Voice & Video**.
   - Keep **Input Device** on **your real microphone** (so Discord friends never hear their own voices echoed back).
   - Keep **Output Device** on your **Headphones / Default**.

---

## 🚀 Usage

1. Launch **OneMic Studio** from the **`OneMic`** Desktop shortcut (or run `OneMic.bat` / `pythonw gui.py`).
2. Toggle **Discord Voice Chat**, **Google Chrome**, or any detected app **ON** whenever you want your teammates to hear it.
3. Adjust individual volume sliders so background music or Discord voices sit cleanly underneath your own callouts.
4. Use **🎙️ Listen Myself (Confirm Mic)** or **🎧 Listen Full Output** at the bottom anytime to verify audio levels.

---

## 🔧 Troubleshooting

- **`VB-Audio Virtual Cable (CABLE Input) was not found` error:**
  - Ensure VB-Audio Virtual Cable is installed as Administrator and you have rebooted Windows.
  - Verify `CABLE Input` and `CABLE Output` are enabled in `mmsys.cpl` (Windows Sound Control Panel).
- **Teammates cannot hear you or shared audio:**
  - Confirm your game's Voice Input Device is set to **`CABLE Output (VB-Audio Virtual Cable)`**.
  - Check the live VU meters inside OneMic Studio (`Real Microphone` and `Combined Mic Output`) to confirm signal is flowing.
- **No sound when Chrome is toggled ON:**
  - Make sure Chrome is not muted in Windows Volume Mixer and your headphones are set as the Windows default output device.

---

## 📁 Project Structure

```text
One-mic/
├── audio_engine.py       # Non-blocking PortAudio mixer & WASAPI process loopback engine
├── session_detector.py   # Core Audio session & root process-tree detector
├── gui.py                # CustomTkinter dark UI with live meters & monitoring toggles
├── OneMic.bat            # Silent Windows launcher (uses pythonw)
├── setup.bat             # Automated dependency & shortcut installer
├── create_shortcut.ps1   # Portable Desktop shortcut generator
├── requirements.txt      # Python dependencies
├── onemic.ico            # Application icon
├── onemic.png            # PNG icon asset
└── README.md             # Documentation
```
