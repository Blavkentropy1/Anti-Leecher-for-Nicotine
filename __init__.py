# COPYRIGHT (C) 2025 BlavkEntropy1
# COPYRIGHT (C) 2020-2024 Nicotine+ Contributors
# COPYRIGHT (C) 2011 quinox <quinox@users.sf.net>
#
# Based on the Leech Detector plugin bundled with Nicotine+.
#
# GNU GENERAL PUBLIC LICENSE
#    Version 3, 29 June 2007
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin


class Plugin(BasePlugin):

    PLACEHOLDERS = {
        "%files%": "num_files",
        "%folders%": "num_folders",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.settings = {
            "message": "Please consider not being a leecher. Thanks",
            "open_private_chat": False,
            "num_files": 1010,
            "num_folders": 51,
            "send_message_to_leechers": False,
            "ban_leechers": True,
            "ignore_leechers": True,
            "ban_block_ip": False,
            "enable_sus_detector": True,
            "sus_pattern_1000_50": True,
            "sus_custom_patterns": [],
            "auto_unban": True,
            "detected_leechers": []
        }

        self.metasettings = {
            "message": {
                "description": ("Private chat message to send to leechers. Each line is sent as a separate "
                                "message, too many lines may get you temporarily banned for spam!"),
                "type": "textview"
            },
            "open_private_chat": {
                "description": "Open chat tabs when sending private messages",
                "type": "bool"
            },
            "num_files": {"description": "Minimum shared files", "type": "int", "minimum": 0},
            "num_folders": {"description": "Minimum shared folders", "type": "int", "minimum": 1},
            "send_message_to_leechers": {"description": "Send PM to leechers", "type": "bool"},
            "ban_leechers": {"description": "Ban leechers", "type": "bool"},
            "ignore_leechers": {"description": "Ignore leechers", "type": "bool"},
            "ban_block_ip": {"description": "Block leecher IP", "type": "bool"},
            "auto_unban": {
                "description": "Automatically unban/unignore detected leechers when they start sharing enough",
                "type": "bool"
            },
            "detected_leechers": {
                "description": "Detected leechers",
                "type": "list string"
            },
            "enable_sus_detector": {"description": "Detect suspicious sharing patterns", "type": "bool"},
            "sus_pattern_1000_50": {"description": "1000 files / 50 folders", "type": "bool"},
            "sus_custom_patterns": {
                "description": "Custom suspicious patterns, one per entry as files/folders (e.g. 1500/75)",
                "type": "list string"
            }
        }

        self.probed_users = {}
        self.invalid_patterns_logged = set()

        # Last known contents of the detected leechers list, used to spot
        # users removed by hand in the plugin settings
        self.known_leechers = set()
        self.sync_timer_id = None

    def loaded_notification(self):
        # Enforce minimum requirements
        self.settings["num_files"] = max(
            self.settings["num_files"], self.metasettings["num_files"]["minimum"])
        self.settings["num_folders"] = max(
            self.settings["num_folders"], self.metasettings["num_folders"]["minimum"])

        # Drop duplicates left over from older versions
        self.settings["detected_leechers"] = list(dict.fromkeys(self.settings["detected_leechers"]))

        self.log(
            "Requiring %d files in %d folders. Suspicious patterns: %s",
            (self.settings["num_files"], self.settings["num_folders"],
             ", ".join("%d/%d" % pattern for pattern in sorted(self.get_sus_patterns())) or "none")
        )

        # Nicotine+ doesn't notify plugins when their settings are saved,
        # so check the detected leechers list for removals periodically
        self.known_leechers = set(self.settings["detected_leechers"])
        self.sync_timer_id = events.schedule(delay=2, callback=self.sync_detected_leechers, repeat=True)

    def disable(self):
        if self.sync_timer_id is not None:
            events.cancel_scheduled(self.sync_timer_id)
            self.sync_timer_id = None

    def sync_detected_leechers(self):
        current = set(self.settings["detected_leechers"])
        removed = self.known_leechers - current
        self.known_leechers = current

        for user in removed:
            # Don't punish the user again this session
            self.probed_users[user] = "okay"
            self.log("%s was removed from the detected leechers list.", user)
            self.undo_punishment(user, "Removed from detected leechers list")

    def get_sus_patterns(self):
        """Built on every check, so changes in the plugin settings apply
        straight away without reloading the plugin."""

        patterns = set()

        if self.settings["sus_pattern_1000_50"]:
            patterns.add((1000, 50))

        for entry in self.settings["sus_custom_patterns"]:
            try:
                num_files, num_folders = (int(value) for value in entry.replace(" ", "").split("/"))
                if num_files < 0 or num_folders < 0:
                    raise ValueError
            except ValueError:
                if entry not in self.invalid_patterns_logged:
                    self.invalid_patterns_logged.add(entry)
                    self.log("Ignoring invalid suspicious pattern '%s', expected files/folders (e.g. 1500/75).",
                             entry)
                continue

            patterns.add((num_files, num_folders))

        return patterns

    # Actions #

    def send_pm(self, user):
        if not self.settings["message"]:
            return

        for line in self.settings["message"].splitlines():
            for placeholder, option_key in self.PLACEHOLDERS.items():
                line = line.replace(placeholder, str(self.settings[option_key]))

            try:
                self.send_private(user, line, show_ui=self.settings["open_private_chat"], switch_page=False)
            except Exception as error:
                self.log("Failed to send PM to %s: %s", (user, error))

    def punish(self, user, reason):
        actions = []

        if self.settings["ban_leechers"]:
            self.core.network_filter.ban_user(user)
            actions.append("banned")

        if self.settings["ignore_leechers"]:
            self.core.network_filter.ignore_user(user)
            actions.append("ignored")

        if self.settings["ban_block_ip"]:
            # Requests the IP address from the server if it isn't known yet
            self.core.network_filter.ban_user_ip(user)
            actions.append("IP blocked")

        if self.settings["send_message_to_leechers"]:
            self.send_pm(user)
            actions.append("messaged")

        self.probed_users[user] = "processed_leecher"

        if user not in self.settings["detected_leechers"]:
            self.settings["detected_leechers"].append(user)

        self.known_leechers.add(user)

        self.log("%s: %s. Action: %s.", (reason, user, ", ".join(actions) or "logged only"))

    def accept(self, user, num_files, num_folders, is_buddy=False):
        was_detected = user in self.settings["detected_leechers"]

        if was_detected:
            self.settings["detected_leechers"].remove(user)

        # Removed by the plugin itself, not by hand
        self.known_leechers.discard(user)

        self.probed_users[user] = "okay"

        if is_buddy:
            self.log("Buddy %s is sharing %d files in %d folders. Not complaining.",
                     (user, num_files, num_folders))
        else:
            self.log("User %s meets requirements (%d files, %d folders).", (user, num_files, num_folders))

        # Only undo bans this plugin made, never manual ones
        if was_detected and self.settings["auto_unban"]:
            self.undo_punishment(user, "Now meets requirements")

    def undo_punishment(self, user, reason):
        network_filter = self.core.network_filter
        actions = []

        if network_filter.is_user_banned(user):
            network_filter.unban_user(user)
            actions.append("unbanned")

        if network_filter.is_user_ignored(user):
            network_filter.unignore_user(user)
            actions.append("unignored")

        if network_filter.is_user_ip_banned(user):
            network_filter.unban_user_ip(user)
            actions.append("IP unblocked")

        if actions:
            self.log("%s: %s. Action: %s.", (reason, user, ", ".join(actions)))

    # Detection #

    def check_user(self, user, num_files, num_folders, source="server"):
        num_files = num_files or 0
        num_folders = num_folders or 0
        state = self.probed_users.get(user)

        if state is None or state == "okay":
            # Not watching this user, or already accepted
            return

        if state == "requesting_shares" and source != "peer":
            # Waiting for the real numbers from the peer, ignore server stats
            return

        if user in self.core.buddies.users:
            self.accept(user, num_files, num_folders, is_buddy=True)
            return

        if self.settings["enable_sus_detector"] and (num_files, num_folders) in self.get_sus_patterns():
            if state.startswith("requesting"):
                self.punish(user, "Suspicious share pattern (%d files / %d folders)" % (num_files, num_folders))
            return

        if num_files >= self.settings["num_files"] and num_folders >= self.settings["num_folders"]:
            self.accept(user, num_files, num_folders)
            return

        if not state.startswith("requesting"):
            # Already dealt with this session
            return

        if user in self.settings["detected_leechers"]:
            # Already dealt with in a previous session
            self.probed_users[user] = "processed_leecher"
            return

        if (num_files <= 0 or num_folders <= 0) and state != "requesting_shares":
            # SoulseekQt only sends its share counts to the server on startup,
            # so verify the real numbers with the peer
            self.log("User %s shows 0 shares; requesting share list to verify…", user)
            self.probed_users[user] = "requesting_shares"
            self.core.userbrowse.request_user_shares(user)
            return

        self.punish(user, "Leecher detected (%d files / %d folders)" % (num_files, num_folders))

    # Notifications #

    def upload_queued_notification(self, user, virtual_path, real_path):
        if user in self.probed_users:
            return

        self.probed_users[user] = "requesting_stats"

        if user not in self.core.users.watched:
            # Transfer manager will request the stats from the server shortly
            return

        # Cached stats may be outdated, request fresh ones
        self.core.users.request_user_stats(user)

    def user_stats_notification(self, user, stats):
        self.check_user(
            user,
            num_files=stats.get("files", 0),
            num_folders=stats.get("dirs", 0),
            source=stats.get("source", "server")
        )
