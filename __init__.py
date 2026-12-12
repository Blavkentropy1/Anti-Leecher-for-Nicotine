# COPYRIGHT (C) 2025 BlavkEntropy1
# COPYRIGHT (C) 2020-2024 Nicotine+ Contributors
# COPYRIGHT (C) 2011 quinox <quinox@users.sf.net>
#
# Based on the Leech Detector plugin bundled with Nicotine+.
# Bot detection and minimum speed monitor adapted from AL++ (C0unt_Zer0, BlavkEntropy1).
# Thanks to Reddit user u/saab_gobbler.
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

import os
import re
import shutil
import sqlite3
import sys
import time

from pynicotine.config import config
from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin


class BanDatabase:
    """Remembers who was caught, why, how often and until when. Lives in the plugin
    folder, so keep anti_leecher.db when replacing the folder with a new version.

    A user can have two records: "leecher" (share checks and bots) and "slow" (speed check)."""

    SCHEMA = """
        CREATE TABLE IF NOT EXISTS bans (
            user TEXT NOT NULL,
            category TEXT NOT NULL,
            reason TEXT NOT NULL,
            offences INTEGER NOT NULL DEFAULT 0,
            expires_at REAL,
            banned INTEGER NOT NULL DEFAULT 1,
            ignored INTEGER NOT NULL DEFAULT 1,
            active INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (user, category)
        );
        CREATE TABLE IF NOT EXISTS events (
            time REAL NOT NULL,
            user TEXT NOT NULL,
            category TEXT NOT NULL,
            event TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS ended (
            user TEXT NOT NULL,
            category TEXT NOT NULL,
            time REAL NOT NULL,
            PRIMARY KEY (user, category)
        );
        CREATE TABLE IF NOT EXISTS removed_totals (
            event TEXT NOT NULL,
            category TEXT NOT NULL,
            users INTEGER NOT NULL,
            PRIMARY KEY (event, category)
        );
        CREATE INDEX IF NOT EXISTS events_by_type ON events (event, category, time);
        PRAGMA user_version = 1;
    """

    def __init__(self, path):
        self.connection = sqlite3.connect(path, isolation_level=None, timeout=2)

        try:
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA journal_mode = WAL")
            self.connection.execute("PRAGMA synchronous = NORMAL")
            self.connection.executescript(self.SCHEMA)
        except sqlite3.Error:
            self.connection.close()
            raise

    def close(self):
        self.connection.close()

    def get(self, user, category):
        return self.connection.execute(
            "SELECT * FROM bans WHERE user = ? AND category = ?", (user, category)).fetchone()

    def is_active(self, user, category):
        record = self.get(user, category)
        return record is not None and bool(record["active"])

    def get_active(self, category=None):
        """Active records, soonest unban first and permanent bans last."""
        return self.connection.execute(
            "SELECT * FROM bans WHERE active AND (? IS NULL OR category = ?) "
            "ORDER BY expires_at IS NULL, expires_at, user", (category, category)).fetchall()

    def get_expired(self, category, now):
        return self.connection.execute(
            "SELECT * FROM bans WHERE active AND category = ? AND expires_at <= ?", (category, now)).fetchall()

    def save(self, user, category, reason, offences, expires_at, banned=True, ignored=True):
        self.connection.execute(
            "INSERT OR REPLACE INTO bans VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
            (user, category, reason, offences, expires_at, bool(banned), bool(ignored)))
        self.connection.execute("DELETE FROM ended WHERE user = ? AND category = ?", (user, category))

    def deactivate(self, user, category):
        changed = self.connection.execute(
            "UPDATE bans SET active = 0 WHERE user = ? AND category = ? AND active", (user, category)).rowcount

        if changed:
            self.connection.execute("INSERT OR REPLACE INTO ended VALUES (?, ?, ?)", (user, category, time.time()))

    def remove_old(self, max_age):
        """Delete users whose last ban ended more than max_age seconds ago. Returns how
        many were deleted. They stay included in the total statistics."""

        now = time.time()
        execute = self.connection.execute
        execute("BEGIN IMMEDIATE")

        try:
            # Bans that ended before end times were saved count from now
            execute("INSERT OR IGNORE INTO ended SELECT user, category, ? FROM bans WHERE NOT active", (now,))

            old = execute(
                "SELECT user, category FROM bans JOIN ended USING (user, category) "
                "WHERE NOT active AND time < ?", (now - max_age,)).fetchall()

            for user, category in old:
                for (event,) in execute(
                        "SELECT DISTINCT event FROM events WHERE user = ? AND category = ?",
                        (user, category)).fetchall():
                    execute("INSERT OR IGNORE INTO removed_totals VALUES (?, ?, 0)", (event, category))
                    execute("UPDATE removed_totals SET users = users + 1 WHERE event = ? AND category = ?",
                            (event, category))

                for table in ("events", "ended", "bans"):
                    execute("DELETE FROM %s WHERE user = ? AND category = ?" % table, (user, category))

            execute("COMMIT")
        except sqlite3.Error:
            execute("ROLLBACK")
            raise

        if old:
            # Give the freed space back
            execute("VACUUM")

        return len(old)

    def reset_offences(self, user, category):
        self.connection.execute(
            "UPDATE bans SET offences = 0 WHERE user = ? AND category = ?", (user, category))

    def add_event(self, user, category, event, reason="", when=None):
        self.connection.execute(
            "INSERT INTO events VALUES (?, ?, ?, ?, ?)",
            (time.time() if when is None else when, user, category, event, reason))

    def count_users(self, event, category, since=0):
        count = self.connection.execute(
            "SELECT COUNT(DISTINCT user) FROM events WHERE event = ? AND category = ? AND time >= ?",
            (event, category, since)).fetchone()[0]

        if not since:
            removed = self.connection.execute(
                "SELECT users FROM removed_totals WHERE event = ? AND category = ?", (event, category)).fetchone()
            count += removed[0] if removed else 0

        return count


class Plugin(BasePlugin):

    PLACEHOLDERS = {
        "%files%": "num_files",
        "%folders%": "num_folders",
    }

    # Timer
    CHECK_INTERVAL = 1.0         # seconds between ticks
    IDLE_RESET = 300.0           # forget a user's speed counter after this long without active uploads

    TIME_UNITS = {"seconds": 1.0, "minutes": 60.0, "hours": 3600.0}
    SPEED_UNITS = {"kb/s": 1024.0, "mb/s": 1024.0 * 1024.0}
    SIZE_UNITS = {"mb": 1024.0 * 1024.0, "gb": 1024.0 * 1024.0 * 1024.0}

    # Upload statuses that count as "queued by the user" for the speed check threshold
    PENDING_STATUSES = ("queued", "getting status", "transferring")

    # Size of the settings dialog. Nicotine+ shrinks it if the preferences window is smaller.
    SETTINGS_WIDTH = 900
    SETTINGS_HEIGHT = 640
    MAX_LISTED_BANS = 300        # rows on the detected users page
    CLEANUP_INTERVAL = 86400.0   # seconds between database cleanups

    # Filter on the detected users page: name, label, label of the button that unbans them all
    BAN_FILTERS = (
        ("all", "All", "Unban All…"),
        ("timed", "Timer", "Unban All With Timer…"),
        ("permanent", "Permanent", "Unban All Permanent…"),
    )

    DATABASE_NAME = "anti_leecher.db"
    DURATION_UNITS = {"m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}

    # Side menu of the settings dialog. Options missing here end up under "Other".
    SETTINGS_PAGES = (
        ("Leechers", ("num_files", "num_folders", "ban_leechers", "ignore_leechers", "ban_block_ip",
                      "auto_unban")),
        ("Ban timer", ("leech_unban", "leech_unban_time", "leech_unban_unit", "leech_escalate",
                       "leech_repeat_lengths", "forget_days")),
        ("Never ban", ("never_ban", "never_ban_removed")),
        ("Message", ("send_message_to_leechers", "open_private_chat", "message")),
        ("Suspicious shares", ("enable_sus_detector", "sus_pattern_1000_50", "sus_divisible_by_25",
                               "sus_more_folders_than_files", "ban_circumvention", "circumvention_window",
                               "sus_custom_patterns")),
        ("Bots", ("sus_username_u13", "bot_username_prefixes", "bot_username_patterns")),
        ("Slow users", ("speed_ban", "speed_ignore", "speed_exempt_buddies", "speed_min", "speed_unit",
                        "speed_period", "speed_period_unit")),
        ("Slow: threshold", ("speed_require_threshold", "speed_min_downloads", "speed_min_size",
                             "speed_min_size_unit")),
        ("Slow: unban + PM", ("speed_unban", "speed_unban_time", "speed_unban_unit", "speed_send_message",
                              "speed_message")),
        ("Detected users", ("detected_leechers",)),
    )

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
            "sus_divisible_by_25": False,
            "sus_more_folders_than_files": False,
            "ban_circumvention": True,
            "circumvention_window": 10,
            "sus_username_u13": False,
            "bot_username_prefixes": [],
            "bot_username_patterns": [],
            "auto_unban": True,
            "detected_leechers": [],
            "leech_unban": False,
            "leech_unban_time": "6",
            "leech_unban_unit": "Hours",
            "leech_ban_expiry": [],  # only read once, to move old timers to the database
            "leech_escalate": False,
            "leech_repeat_lengths": "24h, 7d, permanent",
            "forget_days": 90,
            "never_ban": [],
            "never_ban_removed": False,

            # Minimum speed check
            "speed_ban": False,
            "speed_ignore": False,
            "speed_period": "120",
            "speed_period_unit": "Seconds",
            "speed_min": "5",
            "speed_unit": "KB/s",
            "speed_exempt_buddies": True,
            "speed_require_threshold": False,
            "speed_min_downloads": 10,
            "speed_min_size": "1",
            "speed_min_size_unit": "GB",
            "speed_unban": False,
            "speed_unban_time": "60",
            "speed_unban_unit": "Minutes",
            "speed_send_message": False,
            "speed_message": "Your download speed is too low, you have been temporarily banned. Please try again later."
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
            "leech_unban": {
                "description": "Only ban/ignore leechers for a set amount of time (not bots or suspicious patterns)",
                "type": "bool"
            },
            "leech_unban_time": {"description": "Leecher ban length:", "type": "string"},
            "leech_unban_unit": {
                "description": "Time unit:",
                "type": "dropdown",
                "options": ("Minutes", "Hours")
            },
            "leech_escalate": {
                "description": "Longer bans for repeat offenders (starts over once they share enough)",
                "type": "bool"
            },
            "leech_repeat_lengths": {
                "description": "2nd, 3rd, 4th… ban (m, h, d, w or permanent):",
                "type": "string"
            },
            "forget_days": {
                "description": "Forget users who haven't been banned for this many days (0 = never):",
                "type": "int",
                "minimum": 0
            },
            "never_ban": {
                "description": "Never ban these users",
                "type": "list string"
            },
            "never_ban_removed": {
                "description": "Add users to this list when you remove them from the detected leechers list",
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
            },
            "sus_divisible_by_25": {
                "description": "File AND folder counts both divisible by 25 (e.g. 150/25, 1000/100)",
                "type": "bool"
            },
            "sus_more_folders_than_files": {
                "description": "More folders than files",
                "type": "bool"
            },
            "ban_circumvention": {
                "description": ("Keep suspicious users banned if they change their file/folder counts "
                                "shortly after being flagged"),
                "type": "bool"
            },
            "circumvention_window": {
                "description": "Ban circumvention window (seconds after being flagged):",
                "type": "int",
                "minimum": 1
            },
            "sus_username_u13": {
                "description": "Treat 13-character usernames starting with 'u' as bots",
                "type": "bool"
            },
            "bot_username_prefixes": {
                "description": "Bot username prefixes (e.g. optbatch, musicpilot, slsk_):",
                "type": "list string"
            },
            "bot_username_patterns": {
                "description": "Bot username patterns (regular expressions, case-sensitive):",
                "type": "list string"
            },

            # Minimum speed check
            "speed_ban": {
                "description": "Ban users whose average download speed from you is too low",
                "type": "bool"
            },
            "speed_ignore": {
                "description": "Ignore users whose average download speed from you is too low",
                "type": "bool"
            },
            "speed_period": {"description": "Length of speed check:", "type": "string"},
            "speed_period_unit": {
                "description": "Time unit:",
                "type": "dropdown",
                "options": ("Seconds", "Minutes", "Hours")
            },
            "speed_min": {"description": "Minimum download speed:", "type": "string"},
            "speed_unit": {
                "description": "Speed unit:",
                "type": "dropdown",
                "options": ("KB/s", "MB/s")
            },
            "speed_exempt_buddies": {"description": "Never speed ban buddies", "type": "bool"},
            "speed_require_threshold": {
                "description": "Only enforce speed bans if number or size of queued downloads is above the threshold",
                "type": "bool"
            },
            "speed_min_downloads": {"description": "Number of downloads:", "type": "int", "minimum": 0},
            "speed_min_size": {"description": "Total size of downloads:", "type": "string"},
            "speed_min_size_unit": {
                "description": "Size unit:",
                "type": "dropdown",
                "options": ("MB", "GB")
            },
            "speed_unban": {
                "description": "Unban after set amount of time (speed bans only)",
                "type": "bool"
            },
            "speed_unban_time": {"description": "Amount of time:", "type": "string"},
            "speed_unban_unit": {
                "description": "Time unit:",
                "type": "dropdown",
                "options": ("Minutes", "Hours")
            },
            "speed_send_message": {
                "description": "Send a PM to users who are too slow (works without ban/ignore)",
                "type": "bool"
            },
            "speed_message": {
                "description": "Private message to send to users who are too slow:",
                "type": "textview"
            }
        }

        self.probed_users = {}
        self.invalid_patterns_logged = set()
        self.invalid_lengths_logged = set()
        self.invalid_regexes_logged = set()
        self.next_cleanup = 0
        self.database = None

        # Ban circumvention
        self.pattern_flagged = {}         # user -> (files, folders, time) when flagged as suspicious
        self.circumventing_users = set()  # users caught changing their counts to dodge the check

        # Last known contents of the detected leechers list, used to spot
        # users removed by hand in the plugin settings
        self.known_leechers = set()
        self.timer_id = None

        # Minimum speed check state
        self.user_states = {}      # user -> measurement window state
        self.messaged_users = {}   # user -> seconds idle, for users already messaged by a message-only speed check
        self.offsets = {}          # id(transfer) -> last seen byte offset
        self.last_tick = None
        self.warned_invalid = False

        # Settings dialog class and its original method, while the side menu is installed
        self.patched_dialog = None
        self.original_add_options = None
        self.original_on_ok = None
        self.menu_failed = False
        self.opened_leechers = []  # detected leechers list when the settings dialog was opened
        self.resized_dialog = None  # (dialog, original width, original height)
        self.ban_filter = "all"
        self.filter_widgets = None   # (filter name -> radio button, unban all button)
        self.timer_view = None     # [list box, summary label, row keys, time labels] on the detected users page

    def loaded_notification(self):
        # Nicotine+ names plugins after their folder. A leading space makes the
        # saved settings line start with whitespace, which the config parser
        # reads as a continuation of the previous line, so settings are lost
        # on every restart.
        if self.internal_name and self.internal_name != self.internal_name.strip():
            self.log(
                "WARNING: the plugin folder name '%s' starts or ends with a space. Settings will NOT be "
                "saved between restarts. Remove the space from the folder name and re-enable the plugin.",
                self.internal_name
            )

        # Enforce minimum requirements
        for key in ("num_files", "num_folders", "circumvention_window"):
            self.settings[key] = max(self.settings[key], self.metasettings[key]["minimum"])

        # Drop duplicates left over from older versions
        self.settings["detected_leechers"] = list(dict.fromkeys(self.settings["detected_leechers"]))

        self.log(
            "Requiring %d files in %d folders. Suspicious patterns: %s",
            (self.settings["num_files"], self.settings["num_folders"],
             ", ".join("%d/%d" % pattern for pattern in sorted(self.get_sus_patterns())) or "none")
        )

        # Nicotine+ doesn't notify plugins when their settings are saved,
        # so check the detected leechers list for removals periodically
        self.open_database()
        self.known_leechers = set(self.settings["detected_leechers"])
        self.last_tick = time.monotonic()
        self.timer_id = events.schedule(delay=self.CHECK_INTERVAL, callback=self.tick, repeat=True)

    def disable(self):
        if self.timer_id is not None:
            events.cancel_scheduled(self.timer_id)
            self.timer_id = None

        self.remove_settings_menu()
        self.user_states.clear()
        self.offsets.clear()
        self.messaged_users.clear()

        if self.database is not None:
            self.database.close()
            self.database = None

    # Database #

    def get_database_path(self):
        """Path in the plugin folder. Moves the database there from the Nicotine+ data
        folder, where the first version kept it."""

        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), self.DATABASE_NAME)
        old_path = os.path.join(config.data_folder_path, self.DATABASE_NAME)

        if os.path.exists(path) or not os.path.exists(old_path):
            return path

        try:
            # Write recent changes to the main file first, so a single file can be moved
            connection = sqlite3.connect(old_path, isolation_level=None, timeout=2)

            try:
                mode = connection.execute("PRAGMA journal_mode = DELETE").fetchone()[0]
            finally:
                connection.close()

            if mode != "delete":
                raise OSError("database is in use")

            shutil.move(old_path, path)
        except (sqlite3.Error, OSError) as error:
            self.log("Couldn't move the database to the plugin folder, using %s: %s", (old_path, error))
            return old_path

        self.log("Moved the database to %s", path)
        return path

    def open_database(self):
        path = self.get_database_path()

        try:
            self.database = BanDatabase(path)
        except (sqlite3.Error, OSError) as error:
            # Old timers stay in the settings, so nothing is lost if this is fixed later
            self.log("WARNING: can't open %s (%s). Ban timers and statistics will be lost when the plugin "
                     "is stopped.", (path, error))
            self.database = BanDatabase(":memory:")
            self.import_detected_leechers()
            return

        self.import_detected_leechers()
        self.settings["leech_ban_expiry"] = []

    def import_detected_leechers(self):
        """Create records for users detected by older versions, and repair differences
        left by a crash, since Nicotine+ saves its own settings less often."""

        network_filter = self.core.network_filter
        detected = set(self.settings["detected_leechers"])
        old_timers = {}

        for entry in self.settings["leech_ban_expiry"]:
            expires_at, _, user = entry.partition(" ")
            old_timers[user] = self._to_float(expires_at)

        for user in detected | set(old_timers):
            record = self.database.get(user, "leecher")

            if record is None:
                self.database.save(user, "leecher", "Caught before reasons were saved", 1, old_timers.get(user))
                self.database.add_event(user, "leecher", "caught", when=0)

            elif not record["active"]:
                # Keeps the old unban time, so an already expired ban is lifted straight away
                self.database.save(user, "leecher", record["reason"], record["offences"], record["expires_at"])

        for record in self.database.get_active("leecher"):
            user = record["user"]

            if user not in detected and not (
                    network_filter.is_user_banned(user) or network_filter.is_user_ignored(user)):
                self.database.deactivate(user, "leecher")

    def clean_database(self):
        """Once a day, and when the plugin starts."""

        now = time.time()

        if now < self.next_cleanup:
            return

        self.next_cleanup = now + self.CLEANUP_INTERVAL
        days = self.settings["forget_days"]

        if days <= 0:
            return

        try:
            removed = self.database.remove_old(days * 86400.0)
        except sqlite3.Error as error:
            self.log("Couldn't clean up the database, trying again tomorrow: %s", error)
            return

        if removed:
            self.log("Database cleanup: forgot %d users who haven't been banned for %d days.", (removed, days))

    def is_never_ban(self, user):
        return any(user == entry.strip() for entry in self.settings["never_ban"])

    def process_never_ban(self):
        """Lift existing bans of users who were added to the never ban list."""

        for entry in list(self.settings["never_ban"]):
            user = entry.strip()

            if self.database.is_active(user, "leecher"):
                self.known_leechers.discard(user)

                if user in self.settings["detected_leechers"]:
                    self.settings["detected_leechers"].remove(user)

                self.forgive(user)
                self.undo_punishment(user, "On the never ban list")

            record = self.database.get(user, "slow")

            if record is not None and record["active"]:
                self.undo_slow_punishment(record, "On the never ban list")

            self.probed_users.pop(user, None)

    def forgive(self, user):
        """Start counting from the first ban again."""
        self.database.reset_offences(user, "leecher")
        self.pattern_flagged.pop(user, None)
        self.circumventing_users.discard(user)

    # Settings side menu #

    def install_settings_menu(self):
        """Nicotine+ only shows plugin settings as one long list, so rearrange our
        own dialog into pages. Does nothing in headless mode, and falls back to
        the normal list if a Nicotine+ update changes the dialog."""

        if self.patched_dialog is not None or self.menu_failed:
            return

        # Only loaded once the preferences have been opened
        module = sys.modules.get("pynicotine.gtkgui.dialogs.pluginsettings")
        dialog_class = getattr(module, "PluginSettings", None)

        if dialog_class is None:
            return

        original = getattr(dialog_class, "_add_options", None)
        original_on_ok = getattr(dialog_class, "on_ok", None)

        if original is None or original_on_ok is None:
            self.menu_failed = True
            self.log("Settings side menu isn't supported by this Nicotine+ version, using the normal list.")
            return

        plugin = self

        def add_options(dialog, *args, **kwargs):
            original(dialog, *args, **kwargs)

            # All plugins share one dialog, so start from its normal size
            plugin.restore_dialog_size()

            # Leave the dialogs of other plugins alone
            if dialog.plugin_id != plugin.internal_name:
                return

            plugin.opened_leechers = list(plugin.settings["detected_leechers"])
            plugin.timer_view = None

            try:
                plugin.build_settings_menu(dialog)
                plugin.enlarge_dialog(dialog)
            except Exception as error:
                plugin.timer_view = None
                plugin.log("Couldn't build the settings side menu, using the normal list: %s", error)
                original(dialog, *args, **kwargs)

        def on_ok(dialog, *args, **kwargs):
            if dialog.plugin_id != plugin.internal_name:
                original_on_ok(dialog, *args, **kwargs)
                return

            live = list(plugin.settings["detected_leechers"])
            original_on_ok(dialog, *args, **kwargs)
            plugin.merge_detected_leechers(live)

        dialog_class._add_options = add_options
        dialog_class.on_ok = on_ok
        self.patched_dialog = dialog_class
        self.original_add_options = original
        self.original_on_ok = original_on_ok

    def remove_settings_menu(self):
        if self.patched_dialog is not None:
            self.patched_dialog._add_options = self.original_add_options
            self.patched_dialog.on_ok = self.original_on_ok
            self.patched_dialog = None
            self.original_add_options = None
            self.original_on_ok = None

        self.restore_dialog_size()
        self.timer_view = None

    def enlarge_dialog(self, dialog):
        self.resized_dialog = (dialog, dialog.default_width, dialog.default_height)
        dialog.default_width = self.SETTINGS_WIDTH
        dialog.default_height = self.SETTINGS_HEIGHT

    def restore_dialog_size(self):
        if self.resized_dialog is not None:
            dialog, dialog.default_width, dialog.default_height = self.resized_dialog
            self.resized_dialog = None

    def merge_detected_leechers(self, live):
        """The dialog saves the list as it was when opened. Apply only the user's own
        edits, so users detected or unbanned in the meantime aren't reverted."""

        opened = set(self.opened_leechers)
        saved = self.settings["detected_leechers"]
        removed = opened - set(saved)
        added = [user for user in saved if user not in opened]

        self.settings["detected_leechers"] = list(dict.fromkeys(
            [user for user in live if user not in removed] + added
        ))

    @staticmethod
    def ordinal(number):
        suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
        return "%d%s" % (number, suffix)

    def format_ban_status(self, record):
        expires_at = record["expires_at"]

        if not self.is_punished(record["user"]):
            return "Not banned"

        if expires_at is None:
            return "Permanently banned"

        if not self.settings["leech_unban" if record["category"] == "leecher" else "speed_unban"]:
            return "Paused (ban timer is off)"

        now = time.time()
        minutes, seconds = divmod(max(0, int(expires_at - now)), 60)
        hours, minutes = divmod(minutes, 60)
        days, hours = divmod(hours, 24)

        if days:
            left = "%dd %dh" % (days, hours)
        elif hours:
            left = "%dh %02dm" % (hours, minutes)
        elif minutes:
            left = "%dm %02ds" % (minutes, seconds)
        else:
            left = "%ds" % seconds

        local = time.localtime(expires_at)
        same_day = local[:3] == time.localtime(now)[:3]

        return "Unban at %s (%s left)" % (time.strftime("%H:%M" if same_day else "%a %d %b %H:%M", local), left)

    def format_statistics(self):
        now = time.localtime()
        midnight = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, -1))
        count = self.database.count_users

        text = "Leechers caught: %d today, %d total. Started sharing afterwards: %d." % (
            count("caught", "leecher", midnight), count("caught", "leecher"), count("reformed", "leecher"))

        slow = count("caught", "slow")
        if slow:
            text += " Slow users: %d today, %d total." % (count("caught", "slow", midnight), slow)

        return text

    def unban_users(self, users, dialog=None, add_to_never_ban=False):
        """Lift every ban/ignore this plugin made for these users. Like removing them from
        the detected leechers list, they are left alone for the rest of the session."""

        for user in users:
            # Removed by the plugin itself, not by hand
            self.known_leechers.discard(user)

            if user in self.settings["detected_leechers"]:
                self.settings["detected_leechers"].remove(user)

            self.probed_users[user] = "okay"
            self.forgive(user)

            if self.database.is_active(user, "leecher"):
                self.undo_punishment(user, "Unbanned by hand")

            record = self.database.get(user, "slow")

            if record is not None and record["active"]:
                self.undo_slow_punishment(record, "Unbanned by hand")

            if add_to_never_ban and not self.is_never_ban(user):
                self.settings["never_ban"].append(user)

                if dialog is not None:
                    # Applying the dialog saves the rows it shows
                    treeview = dialog.option_widgets["never_ban"]
                    treeview.row_id += 1
                    treeview.add_row([user, treeview.row_id])

        if dialog is not None:
            treeview = dialog.option_widgets["detected_leechers"]
            users = set(users)

            for iterator in list(treeview.iterators.values()):
                if treeview.get_row_value(iterator, "description") in users:
                    treeview.remove_row(iterator)

        self.refresh_timer_view(force=True)

    def get_selected_bans(self):
        list_box, _summary, keys, _labels = self.timer_view
        return list(dict.fromkeys(keys[row.get_index()][0] for row in list_box.get_selected_rows()))

    def on_unban_selected(self, _button, dialog):
        self.unban_users(self.get_selected_bans(), dialog, self.settings["never_ban_removed"])

    def is_punished(self, user):
        network_filter = self.core.network_filter
        return (network_filter.is_user_banned(user) or network_filter.is_user_ignored(user)
                or network_filter.is_user_ip_banned(user))

    def filter_bans(self, records, ban_filter):
        if ban_filter == "timed":
            return [record for record in records if record["expires_at"] is not None]

        if ban_filter == "permanent":
            return [record for record in records
                    if record["expires_at"] is None and self.is_punished(record["user"])]

        return records

    def on_ban_filter(self, button, ban_filter):
        # Also called for the button that was turned off
        if button.get_active():
            self.ban_filter = ban_filter
            self.refresh_timer_view(force=True)

    def on_unban_all(self, _button, dialog):
        from pynicotine.gtkgui.widgets.dialogs import OptionDialog

        users = {record["user"] for record in self.filter_bans(self.database.get_active(), self.ban_filter)}
        message = "Unban all %d users banned by this plugin, and clear the detected leechers list?"

        if self.ban_filter == "all":
            users.update(self.settings["detected_leechers"])
        elif self.ban_filter == "timed":
            message = "Unban the %d users whose ban has a timer? Permanent bans are kept."
        else:
            message = "Unban the %d permanently banned users? Bans with a timer are kept."

        if not users:
            return

        OptionDialog(
            parent=dialog,
            title="Unban All",
            message=message % len(users),
            destructive_response_id="ok",
            callback=self.on_unban_all_response,
            callback_data=(sorted(users), dialog)
        ).present()

    def on_unban_all_response(self, _dialog, _response_id, data):
        # The plugin may have been turned off while the question was open
        if self.database is not None:
            self.unban_users(*data)

    def build_timer_view(self, dialog, page, add):
        from gi.repository import Gtk

        # Allow removing several users at once from the normal list as well
        dialog.option_widgets["detected_leechers"].widget.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)

        summary = Gtk.Label(xalign=0, wrap=True, visible=True)
        list_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE, visible=True)
        scrolled_window = Gtk.ScrolledWindow(
            child=list_box, hexpand=True, vexpand=True, min_content_height=125,
            hscrollbar_policy=Gtk.PolicyType.NEVER, visible=True
        )

        scrolled_window.get_style_context().add_class("border-bottom")

        buttons = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, visible=True)
        unban_selected = Gtk.Button(label="Unban Selected", sensitive=False, visible=True)
        unban_selected.connect("clicked", self.on_unban_selected, dialog)
        unban_all = Gtk.Button(label="Unban All…", visible=True)
        unban_all.connect("clicked", self.on_unban_all, dialog)

        for button in (unban_selected, unban_all):
            button.get_style_context().add_class("flat")
            add(buttons, button)

        list_box.connect(
            "selected-rows-changed", lambda box: unban_selected.set_sensitive(bool(box.get_selected_rows())))

        filter_box = Gtk.Box(spacing=18, visible=True)
        radio_class = Gtk.CheckButton if Gtk.get_major_version() >= 4 else Gtk.RadioButton
        radios = {}
        self.ban_filter = "all"

        for ban_filter, label, _unban_label in self.BAN_FILTERS:
            radio = radio_class(group=next(iter(radios.values()), None), label=label, visible=True)
            radio.set_active(ban_filter == self.ban_filter)
            radio.connect("toggled", self.on_ban_filter, ban_filter)
            radios[ban_filter] = radio
            add(filter_box, radio)

        self.filter_widgets = (radios, unban_all)

        frame_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(frame_box, scrolled_window)
        add(frame_box, buttons)
        add(page, summary)
        add(page, filter_box)
        add(page, Gtk.Frame(child=frame_box, visible=True))

        self.timer_view = [list_box, summary, None, []]
        self.refresh_timer_view(force=True)

    def refresh_timer_view(self, force=False):
        """Update the countdowns while the detected users page is on screen."""

        if self.timer_view is None:
            return

        list_box, summary, old_keys, labels = self.timer_view

        if not force and not list_box.get_mapped():
            return

        from gi.repository import Gtk, Pango

        all_records = self.database.get_active()
        records = self.filter_bans(all_records, self.ban_filter)
        summary_text = self.format_statistics()
        radios, unban_all = self.filter_widgets

        for ban_filter, label, unban_label in self.BAN_FILTERS:
            radios[ban_filter].set_label("%s (%d)" % (label, len(self.filter_bans(all_records, ban_filter))))

            if ban_filter == self.ban_filter:
                unban_all.set_label(unban_label)
                unban_all.set_sensitive(bool(records))

        if len(records) > self.MAX_LISTED_BANS:
            summary_text += " Showing the first %d." % self.MAX_LISTED_BANS
            records = records[:self.MAX_LISTED_BANS]

        summary.set_label(summary_text)
        keys = [(record["user"], record["category"], record["reason"], record["offences"]) for record in records]

        # Only rebuild the rows when something other than the time changed
        if keys != old_keys:
            selected = set(self.get_selected_bans()) if old_keys else ()

            for row in list(list_box):
                list_box.remove(row)

            labels.clear()

            for user, _category, reason, offences in keys:
                row = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10,
                              visible=True)
                details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, visible=True)
                name = Gtk.Label(label=user, xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=True)

                if offences > 1:
                    reason = "%s ban · %s" % (self.ordinal(offences), reason)

                reason_label = Gtk.Label(label=reason, xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=True)
                reason_label.get_style_context().add_class("dim-label")
                status = Gtk.Label(xalign=1, visible=True)
                labels.append(status)

                for box, widget in ((details, name), (details, reason_label), (row, details), (row, status)):
                    (box.append if hasattr(box, "append") else box.add)(widget)

                list_box.insert(row, -1)

            self.timer_view[2] = keys

            # Keep the selection when someone is added or unbanned meanwhile
            for index, key in enumerate(keys):
                if key[0] in selected:
                    list_box.select_row(list_box.get_row_at_index(index))

        for record, label in zip(records, labels):
            label.set_label(self.format_ban_status(record))

    def build_settings_menu(self, dialog):
        from gi.repository import Gtk

        container = dialog.primary_container
        rows = list(container)
        names = [name for name, data in dialog.plugin_settings.items() if data.get("type")]

        if len(rows) != len(names):
            raise RuntimeError("unexpected dialog layout")

        def add(box, widget):
            # GTK 4 / GTK 3
            (box.append if hasattr(box, "append") else box.add)(widget)

        widgets = dict(zip(names, rows))
        listed = {name for _title, page_names in self.SETTINGS_PAGES for name in page_names}
        pages = [*self.SETTINGS_PAGES, ("Other", [name for name in names if name not in listed])]

        stack = Gtk.Stack(hexpand=True, vexpand=True, vhomogeneous=False, visible=True)
        sidebar = Gtk.StackSidebar(stack=stack, visible=True)
        layout = Gtk.Box(spacing=18, visible=True)

        for row in rows:
            container.remove(row)

        for title, page_names in pages:
            page_rows = [widgets[name] for name in page_names if name in widgets]

            if not page_rows:
                continue

            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=True)

            if "detected_leechers" in page_names:
                self.build_timer_view(dialog, page, add)

            for row in page_rows:
                add(page, row)

            stack.add_titled(page, title, title)

        add(layout, sidebar)
        add(layout, stack)
        add(container, layout)

    def tick(self):
        try:
            self.install_settings_menu()
            self.sync_detected_leechers()
            self.process_never_ban()
            self.process_leech_unbans()
            self.refresh_timer_view()
            self.process_unbans()
            self.clean_database()
            self.check_speeds()
        except Exception as error:
            self.log("Timer error: %s", error)

    def sync_detected_leechers(self):
        current = set(self.settings["detected_leechers"])

        for user in current - self.known_leechers:
            if not self.database.is_active(user, "leecher"):
                self.database.save(user, "leecher", "Added by hand", 0, None)

        removed = self.known_leechers - current
        self.known_leechers = current

        for user in removed:
            # Don't punish the user again this session
            self.probed_users[user] = "okay"
            self.forgive(user)

            if self.settings["never_ban_removed"] and not self.is_never_ban(user):
                self.settings["never_ban"].append(user)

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

    def is_sus_counts(self, num_files, num_folders):
        """True if the share counts match an enabled suspicious pattern."""

        if not self.settings["enable_sus_detector"]:
            return False

        if (num_files, num_folders) in self.get_sus_patterns():
            return True

        # 0 just means the stats are unknown, so the rules below need real counts
        if num_files <= 0 or num_folders <= 0:
            return False

        if self.settings["sus_divisible_by_25"] and num_files % 25 == 0 and num_folders % 25 == 0:
            return True

        return bool(self.settings["sus_more_folders_than_files"] and num_folders > num_files)

    def matches_bot_pattern(self, user):
        for entry in self.settings["bot_username_patterns"]:
            pattern = entry.strip()

            if not pattern:
                continue

            try:
                regex = re.compile(pattern)
            except re.error as error:
                if pattern not in self.invalid_regexes_logged:
                    self.invalid_regexes_logged.add(pattern)
                    self.log("Ignoring invalid bot username pattern '%s': %s", (pattern, error))
                continue

            # Something like ".*" or "a*" would ban everyone
            if regex.search(""):
                if pattern not in self.invalid_regexes_logged:
                    self.invalid_regexes_logged.add(pattern)
                    self.log("Ignoring bot username pattern '%s', since it matches every username.", pattern)
                continue

            if regex.search(user):
                return True

        return False

    def is_bot_username(self, user):
        """True if the username matches an enabled bot username pattern."""

        # Ignore blank entries, since an empty prefix would match every user
        prefixes = tuple(
            prefix.strip() for prefix in self.settings["bot_username_prefixes"] if prefix and prefix.strip()
        )

        if prefixes and user.startswith(prefixes):
            return True

        if self.matches_bot_pattern(user):
            return True

        return bool(self.settings["sus_username_u13"] and len(user) == 13 and user.startswith("u"))

    # Actions #

    def send_lines(self, user, lines):
        for line in lines:
            try:
                self.send_private(user, line, show_ui=self.settings["open_private_chat"], switch_page=False)
            except Exception as error:
                self.log("Failed to send PM to %s: %s", (user, error))

    def send_pm(self, user):
        if not self.settings["message"]:
            return

        lines = []
        for line in self.settings["message"].splitlines():
            for placeholder, option_key in self.PLACEHOLDERS.items():
                line = line.replace(placeholder, str(self.settings[option_key]))
            lines.append(line)

        self.send_lines(user, lines)

    def get_repeat_lengths(self):
        """Ban lengths in seconds for the 2nd, 3rd… ban. None means permanent."""

        lengths = []

        for entry in self.settings["leech_repeat_lengths"].lower().split(","):
            entry = entry.strip()

            if not entry:
                continue

            if entry in ("permanent", "forever"):
                lengths.append(None)
                continue

            match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([mhdw])", entry)

            if match and float(match[1]) > 0:
                lengths.append(float(match[1]) * self.DURATION_UNITS[match[2]])
            elif entry not in self.invalid_lengths_logged:
                self.invalid_lengths_logged.add(entry)
                self.log("Ignoring invalid ban length '%s', expected for example 30m, 24h, 7d, 2w or permanent.",
                         entry)

        return lengths

    def get_leech_ban_seconds(self, offences):
        """Length of a user's nth leecher ban. None means permanent."""
        if not self.settings["leech_unban"]:
            return None

        if self.settings["leech_escalate"] and offences > 1:
            lengths = self.get_repeat_lengths()

            if lengths:
                return lengths[min(offences - 2, len(lengths) - 1)]

        unit = str(self.settings["leech_unban_unit"]).strip().lower()
        seconds = self._to_float(self.settings["leech_unban_time"]) * self.TIME_UNITS.get(unit, 3600.0)
        return seconds if seconds > 0 else None

    def process_leech_unbans(self):
        """Lift timed leecher bans. The user is checked again on their next request."""
        if not self.settings["leech_unban"]:
            return

        for record in self.database.get_expired("leecher", time.time()):
            user = record["user"]

            # Removed by the plugin itself, not by hand
            self.known_leechers.discard(user)

            if user in self.settings["detected_leechers"]:
                self.settings["detected_leechers"].remove(user)

            self.probed_users.pop(user, None)
            self.undo_punishment(user, "Leecher ban time is up")

    def punish(self, user, reason, details, timed=False):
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

        record = self.database.get(user, "leecher")
        offences = (record["offences"] if record is not None else 0) + 1
        ban_seconds = self.get_leech_ban_seconds(offences) if timed else None
        expires_at = None if ban_seconds is None else time.time() + ban_seconds

        self.database.save(user, "leecher", details, offences, expires_at)
        self.database.add_event(user, "leecher", "caught", details)

        if offences > 1:
            actions.append("%s ban" % self.ordinal(offences))

        if ban_seconds is not None:
            actions.append("expires in %s" % self.format_duration(ban_seconds))

        self.log("%s: %s. Action: %s.", (reason, user, ", ".join(actions) or "logged only"))

    def accept(self, user, num_files, num_folders, is_buddy=False):
        was_detected = user in self.settings["detected_leechers"]

        if was_detected:
            self.settings["detected_leechers"].remove(user)

        # Removed by the plugin itself, not by hand
        self.known_leechers.discard(user)

        self.probed_users[user] = "okay"
        self.pattern_flagged.pop(user, None)

        if is_buddy:
            self.log("Buddy %s is sharing %d files in %d folders. Not complaining.",
                     (user, num_files, num_folders))
        else:
            self.log("User %s meets requirements (%d files, %d folders).", (user, num_files, num_folders))

        record = self.database.get(user, "leecher")

        if record is not None and record["offences"] > 0:
            self.database.reset_offences(user, "leecher")

            if not is_buddy:
                self.database.add_event(user, "leecher", "reformed")

        # Only undo bans this plugin made, never manual ones
        if was_detected and self.settings["auto_unban"]:
            self.undo_punishment(user, "Now meets requirements")

    def undo_punishment(self, user, reason):
        self.database.deactivate(user, "leecher")

        network_filter = self.core.network_filter
        actions = []

        slow = self.database.get(user, "slow")

        if slow is not None and slow["active"]:
            # Still serving a speed check ban, so let that one lift everything later
            self.database.save(user, "slow", slow["reason"], slow["offences"], slow["expires_at"])
            return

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

    def check_username(self, user):
        """Punish users with bot usernames. Returns True if the user is a bot,
        so the caller should stop processing them."""

        if user in self.core.buddies.users or self.is_never_ban(user) or not self.is_bot_username(user):
            return False

        if self.probed_users.get(user) != "processed_leecher":
            self.punish(user, "Bot username", "Bot name")

        return True

    def is_circumventing(self, user, num_files, num_folders):
        """A user flagged as suspicious who changes their counts shortly afterwards
        (e.g. +1 file) is trying to look legitimate to get unbanned."""

        if not self.settings["ban_circumvention"]:
            return False

        if user in self.circumventing_users:
            return True

        flagged = self.pattern_flagged.get(user)

        if not flagged:
            return False

        flagged_files, flagged_folders, flagged_at = flagged

        if ((num_files, num_folders) != (flagged_files, flagged_folders)
                and num_files > 0 and num_folders > 0
                and time.monotonic() - flagged_at <= self.settings["circumvention_window"]):
            self.circumventing_users.add(user)
            self.log("Ban circumvention: %s changed from %d/%d to %d/%d files/folders. Keeping punishment.",
                     (user, flagged_files, flagged_folders, num_files, num_folders))
            return True

        return False

    def check_user(self, user, num_files, num_folders, source="server"):
        num_files = num_files or 0
        num_folders = num_folders or 0
        state = self.probed_users.get(user)

        if state is None or state == "okay":
            # Not watching this user, or already accepted
            return

        if self.is_never_ban(user):
            self.probed_users.pop(user, None)
            return

        if state == "requesting_shares" and source != "peer":
            # Waiting for the real numbers from the peer, ignore server stats
            return

        if user in self.core.buddies.users:
            self.accept(user, num_files, num_folders, is_buddy=True)
            return

        # Checked before share stats, so auto-unban can't undo it if a bot shares enough
        if self.check_username(user):
            return

        if self.is_circumventing(user, num_files, num_folders):
            return

        if self.is_sus_counts(num_files, num_folders):
            if state.startswith("requesting"):
                self.pattern_flagged[user] = (num_files, num_folders, time.monotonic())
                counts = "%d files / %d folders" % (num_files, num_folders)
                self.punish(user, "Suspicious share pattern (%s)" % counts, "Suspicious pattern: %s" % counts)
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

        counts = "%d files / %d folders" % (num_files, num_folders)
        self.punish(user, "Leecher detected (%s)" % counts, counts, timed=True)

    # Notifications #

    def upload_queued_notification(self, user, virtual_path, real_path):
        if user in self.probed_users or self.is_never_ban(user):
            return

        self.probed_users[user] = "requesting_stats"

        # Username patterns don't need share stats, so check right away
        if self.check_username(user):
            return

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

    # Minimum speed check #

    @staticmethod
    def _to_float(value):
        try:
            return float(str(value).strip().replace(",", "."))
        except (TypeError, ValueError):
            return 0.0

    def get_period_seconds(self):
        unit = str(self.settings["speed_period_unit"]).strip().lower()
        return self._to_float(self.settings["speed_period"]) * self.TIME_UNITS.get(unit, 1.0)

    def get_min_speed_bytes(self):
        unit = str(self.settings["speed_unit"]).strip().lower()
        return self._to_float(self.settings["speed_min"]) * self.SPEED_UNITS.get(unit, 1024.0)

    def get_threshold(self):
        """Return (minimum number of downloads, minimum total size in bytes). 0 means unused."""
        min_downloads = int(self._to_float(self.settings["speed_min_downloads"]))
        unit = str(self.settings["speed_min_size_unit"]).strip().lower()
        min_size = self._to_float(self.settings["speed_min_size"]) * self.SIZE_UNITS.get(unit, 1.0)
        return min_downloads, min_size

    def get_unban_delay(self):
        """Seconds to wait before unbanning, or 0 if timed unbans are off/invalid."""
        if not self.settings["speed_unban"]:
            return 0.0

        unit = str(self.settings["speed_unban_unit"]).strip().lower()
        return max(0.0, self._to_float(self.settings["speed_unban_time"])) * self.TIME_UNITS.get(unit, 60.0)

    @staticmethod
    def format_duration(seconds):
        if seconds >= 172800:
            return "%.1f days" % (seconds / 86400)
        if seconds >= 3600:
            return "%.1f h" % (seconds / 3600)
        return "%.1f min" % (seconds / 60)

    @staticmethod
    def format_speed(bytes_per_second):
        if bytes_per_second >= 1024 * 1024:
            return "%.2f MB/s" % (bytes_per_second / (1024 * 1024))
        return "%.1f KB/s" % (bytes_per_second / 1024)

    def iter_uploads(self):
        return self.core.uploads.transfers.copy().values()

    def get_active_uploads(self):
        """Return {username: [transfer, ...]} for uploads currently transferring data."""
        active = {}
        for transfer in self.iter_uploads():
            if str(transfer.status) == "Transferring":
                active.setdefault(transfer.username, []).append(transfer)

        return active

    def get_pending_uploads(self):
        """Return {username: (number of downloads, total size in bytes)} for uploads queued or running."""
        pending = {}
        for transfer in self.iter_uploads():
            if str(transfer.status).strip().lower() not in self.PENDING_STATUSES:
                continue

            count, size = pending.get(transfer.username, (0, 0))
            pending[transfer.username] = (count + 1, size + (transfer.size or 0))

        return pending

    def meets_threshold(self, count, size):
        """True if the user's queued downloads reach the configured number or total size."""
        min_downloads, min_size = self.get_threshold()

        if min_downloads <= 0 and min_size <= 0:
            return True  # No threshold configured, so nothing to gate on

        return (min_downloads > 0 and count >= min_downloads) or (min_size > 0 and size >= min_size)

    def speed_check_enabled(self):
        """The speed check runs if it can ban, ignore or message users."""
        return bool(
            self.settings["speed_ban"]
            or self.settings["speed_ignore"]
            or (self.settings["speed_send_message"] and self.settings["speed_message"])
        )

    def already_penalized(self, user):
        """True if every enabled speed action has already been applied to the user."""
        ban = self.settings["speed_ban"]
        ignore = self.settings["speed_ignore"]

        if not ban and not ignore:
            # Message-only mode: the only action is a single message per user
            return user in self.messaged_users

        return ((not ban or self.core.network_filter.is_user_banned(user))
                and (not ignore or self.core.network_filter.is_user_ignored(user)))

    def penalize_slow_user(self, user, average_speed):
        network_filter = self.core.network_filter
        actions = []
        banned_by_us = False
        ignored_by_us = False

        if self.settings["speed_ban"]:
            banned_by_us = not network_filter.is_user_banned(user)
            network_filter.ban_user(user)
            actions.append("banned")

        if self.settings["speed_ignore"]:
            ignored_by_us = not network_filter.is_user_ignored(user)
            network_filter.ignore_user(user)
            actions.append("ignored")

        # Only undo what the speed check itself did, never a ban/ignore from elsewhere
        delay = self.get_unban_delay()
        details = "Too slow: %s" % self.format_speed(average_speed)

        if banned_by_us or ignored_by_us:
            record = self.database.get(user, "slow")
            offences = (record["offences"] if record is not None else 0) + 1
            self.database.save(user, "slow", details, offences, time.time() + delay if delay > 0 else None,
                               banned=banned_by_us, ignored=ignored_by_us)
            self.database.add_event(user, "slow", "caught", details)

        if delay > 0 and (banned_by_us or ignored_by_us):
            actions.append("unban in %s" % self.format_duration(delay))

        message = self.settings["speed_message"]
        if self.settings["speed_send_message"] and message:
            self.send_lines(user, message.splitlines())
            self.messaged_users[user] = 0.0
            actions.append("messaged")

        self.log("Too slow (%s): %s. Action: %s.",
                 (self.format_speed(average_speed), user, ", ".join(actions) or "logged only"))

    def undo_slow_punishment(self, record, reason):
        """Undo only what the speed check did, unless the user is also a detected leecher."""

        network_filter = self.core.network_filter
        user = record["user"]
        actions = []

        self.database.deactivate(user, "slow")

        if self.database.is_active(user, "leecher"):
            return

        if record["banned"] and network_filter.is_user_banned(user):
            network_filter.unban_user(user)
            actions.append("unbanned")

        if record["ignored"] and network_filter.is_user_ignored(user):
            network_filter.unignore_user(user)
            actions.append("unignored")

        if actions:
            self.log("%s: %s. Action: %s.", (reason, user, ", ".join(actions)))

    def process_unbans(self):
        """Lift speed check bans/ignores once their time is up."""

        network_filter = self.core.network_filter

        for record in self.database.get_active("slow"):
            user = record["user"]

            # Unbanned by hand in Nicotine+, so a later manual ban isn't ours to lift
            if not network_filter.is_user_banned(user) and not network_filter.is_user_ignored(user):
                self.database.deactivate(user, "slow")

        if not self.settings["speed_unban"]:
            return

        for record in self.database.get_expired("slow", time.time()):
            self.undo_slow_punishment(record, "Speed check time is up")

    def check_speeds(self):
        now = time.monotonic()
        elapsed = min(now - (self.last_tick or now), 5.0)
        self.last_tick = now

        if not self.speed_check_enabled():
            self.user_states.clear()
            self.offsets.clear()
            self.messaged_users.clear()
            return

        period = self.get_period_seconds()
        min_speed = self.get_min_speed_bytes()

        if period <= 0 or min_speed <= 0:
            if not self.warned_invalid:
                self.log("Speed check inactive: period and minimum speed must be numbers greater than 0")
                self.warned_invalid = True
            return

        self.warned_invalid = False
        active = self.get_active_uploads()
        pending = self.get_pending_uploads() if self.settings["speed_require_threshold"] else None

        # Count bytes moved since the last sample
        seen = set()
        user_bytes = {}

        for user, transfers in active.items():
            for transfer in transfers:
                key = id(transfer)
                seen.add(key)

                offset = transfer.current_byte_offset
                if offset is None:
                    delta = (transfer.speed or 0) * elapsed
                else:
                    previous = self.offsets.get(key)
                    delta = max(0, offset - previous) if previous is not None else 0
                    self.offsets[key] = offset

                user_bytes[user] = user_bytes.get(user, 0) + delta

        for key in list(self.offsets):
            if key not in seen:
                del self.offsets[key]

        # Users with no active uploads: pause their counter, forget it after a long idle
        for user in list(self.user_states):
            if user not in active:
                state = self.user_states[user]
                state["idle"] += elapsed
                if state["idle"] >= self.IDLE_RESET:
                    del self.user_states[user]

        for user in list(self.messaged_users):
            if user in active:
                self.messaged_users[user] = 0.0
                continue

            self.messaged_users[user] += elapsed
            if self.messaged_users[user] >= self.IDLE_RESET:
                del self.messaged_users[user]

        for user in active:
            if self.is_never_ban(user) or (
                    self.settings["speed_exempt_buddies"] and user in self.core.buddies.users):
                self.user_states.pop(user, None)
                continue

            if self.already_penalized(user):
                self.user_states.pop(user, None)
                continue

            # Only measure users who have queued enough downloads (by number or total size)
            if pending is not None and not self.meets_threshold(*pending.get(user, (0, 0))):
                self.user_states.pop(user, None)
                continue

            state = self.user_states.setdefault(user, {"bytes": 0.0, "active_time": 0.0, "idle": 0.0})

            state["idle"] = 0.0
            state["bytes"] += user_bytes.get(user, 0)
            state["active_time"] += elapsed

            if state["active_time"] < period:
                continue

            average_speed = state["bytes"] / state["active_time"]

            if average_speed >= min_speed:
                # Fast enough: start a fresh window
                state.update(bytes=0.0, active_time=0.0)
                continue

            del self.user_states[user]
            self.penalize_slow_user(user, average_speed)
