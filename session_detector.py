"""
OneMic Studio - Process Audio Session Detector
Detects running audio applications and sessions using Windows Core Audio (PyCaw)
and process inspection (psutil). Safe to run on background threads.
"""

import comtypes
import psutil
from pycaw.pycaw import AudioUtilities


class AudioSessionDetector:
    @staticmethod
    def get_raw_audio_sessions():
        """Returns all valid, accessible Core Audio sessions (thread-safe COM)."""
        raw_sessions = []
        com_initialized = False
        try:
            try:
                comtypes.CoInitialize()
                com_initialized = True
            except Exception:
                pass

            sessions = AudioUtilities.GetAllSessions()
            for s in sessions:
                if s.Process and s.ProcessId:
                    try:
                        p = psutil.Process(s.ProcessId)
                        raw_sessions.append({
                            'pid': s.ProcessId,
                            'name': p.name(),
                            'state': s.State,  # 0=Inactive, 1=Active, 2=Expired
                            'display_name': s.DisplayName or p.name()
                        })
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
        except Exception as e:
            print(f"Error enumerating audio sessions: {e}")
        finally:
            if com_initialized:
                try:
                    comtypes.CoUninitialize()
                except Exception:
                    pass
        return raw_sessions

    @staticmethod
    def _find_root_pids_for_exe(exe_substring: str, sessions=None):
        """
        Finds the top-level root PID(s) for multi-process apps like Chrome or Discord.
        Because WASAPI Process Loopback captures the entire target process tree,
        targeting the root PID avoids duplicate audio and survives AudioService restarts.
        """
        procs_by_pid = {}
        matching = []
        for p in psutil.process_iter(['pid', 'ppid', 'name']):
            try:
                name = (p.info.get('name') or '').lower()
                if exe_substring in name:
                    try:
                        cmdline = p.cmdline()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        cmdline = []
                    info = {
                        'pid': p.info['pid'],
                        'ppid': p.info.get('ppid'),
                        'name': p.info.get('name'),
                        'cmdline': cmdline,
                    }
                    procs_by_pid[info['pid']] = info
                    matching.append(info)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        if not matching:
            return []

        # Root processes: processes whose parent is NOT another process of the same exe
        roots = []
        for info in matching:
            ppid = info.get('ppid')
            if ppid not in procs_by_pid:
                cmd_str = " ".join(info.get('cmdline') or []).lower()
                # Skip standalone crashpad handlers if main browser/app root exists
                if '--type=crashpad' in cmd_str:
                    continue
                roots.append(info['pid'])

        if roots:
            # Prefer roots that actually have child processes (e.g., main browser/Discord app vs updater)
            parent_pids = {info.get('ppid') for info in matching}
            roots_with_children = [r for r in roots if r in parent_pids]
            if roots_with_children:
                return roots_with_children
            return roots[:1]

        # Fallback to active Core Audio session PIDs if root couldn't be determined
        if sessions is None:
            sessions = AudioSessionDetector.get_raw_audio_sessions()
        return [s['pid'] for s in sessions if exe_substring in s['name'].lower()]

    @classmethod
    def get_discord_candidates(cls, sessions=None):
        """Finds root Discord process PID(s) covering all Discord audio."""
        return cls._find_root_pids_for_exe('discord', sessions=sessions)

    @classmethod
    def get_chrome_candidates(cls, sessions=None):
        """Finds root Chrome process PID(s) covering all tabs and AudioService."""
        return cls._find_root_pids_for_exe('chrome', sessions=sessions)

    @classmethod
    def get_grouped_apps(cls):
        """
        Groups sessions into friendly apps with icons and metadata.
        Returns a dictionary keyed by app_key:
          'discord', 'chrome', or 'app_<name>'
        """
        sessions = cls.get_raw_audio_sessions()
        grouped = {}

        # 1. Discord Card
        discord_pids = cls.get_discord_candidates(sessions=sessions)
        if discord_pids:
            grouped['discord'] = {
                'key': 'discord',
                'name': 'Discord Voice Chat',
                'pids': discord_pids,
                'icon': '🎧',
                'badge': 'VC / Voice',
                'is_active': any(s['state'] == 1 for s in sessions if 'discord' in s['name'].lower())
            }

        # 2. Chrome Card
        chrome_pids = cls.get_chrome_candidates(sessions=sessions)
        if chrome_pids:
            grouped['chrome'] = {
                'key': 'chrome',
                'name': 'Google Chrome (Tabs / Music)',
                'pids': chrome_pids,
                'icon': '🌐',
                'badge': 'Tabs / YouTube',
                'is_active': any(s['state'] == 1 for s in sessions if 'chrome' in s['name'].lower())
            }

        # 3. Other detected audio applications
        other_apps = {}
        for s in sessions:
            name_lower = s['name'].lower()
            if 'discord' in name_lower or 'chrome' in name_lower:
                continue

            pid = s['pid']
            base_name = s['name'].rsplit('.', 1)[0]

            icon = '📱'
            badge = 'App'
            display = base_name

            if 'spotify' in name_lower:
                icon = '🎵'
                badge = 'Music'
                display = 'Spotify Music'
            elif 'firefox' in name_lower:
                icon = '🦊'
                badge = 'Browser'
                display = 'Mozilla Firefox'
            elif 'msedge' in name_lower:
                icon = '🌐'
                badge = 'Browser'
                display = 'Microsoft Edge'
            elif 'valorant' in name_lower:
                icon = '🎯'
                badge = 'Game'
                display = 'Valorant Game Audio'
            elif any(g in name_lower for g in ['game', 'steam', 'epic', 'overwatch', 'apex', 'csgo', 'cs2', 'riot']):
                icon = '🎮'
                badge = 'Game'
            elif any(m in name_lower for m in ['vlc', 'media', 'music', 'player']):
                icon = '🔊'
                badge = 'Media'

            if base_name not in other_apps:
                other_apps[base_name] = {
                    'key': f'app_{base_name}',
                    'name': display,
                    'pids': [pid],
                    'icon': icon,
                    'badge': badge,
                    'is_active': (s['state'] == 1)
                }
            else:
                if pid not in other_apps[base_name]['pids']:
                    other_apps[base_name]['pids'].append(pid)
                if s['state'] == 1:
                    other_apps[base_name]['is_active'] = True

        grouped.update(other_apps)
        return grouped
