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

import copy
import inspect
import csv
import json
import os
import re
import shutil
import sqlite3
import sys
import time

from collections import OrderedDict, deque

from pynicotine.config import config
from pynicotine.events import events
from pynicotine.pluginsystem import BasePlugin


class BanDatabase:
    """Remembers who was caught, why, how often and until when. Lives in the Nicotine+
    data folder, so replacing the plugin folder with a new version doesn't lose it.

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
        CREATE TABLE IF NOT EXISTS requests (
            user TEXT NOT NULL,
            path TEXT NOT NULL,
            time REAL NOT NULL,
            PRIMARY KEY (user, path)
        );
        CREATE TABLE IF NOT EXISTS share_sizes (
            user TEXT PRIMARY KEY,
            size REAL NOT NULL,
            files INTEGER NOT NULL,
            folders INTEGER NOT NULL,
            time REAL NOT NULL,
            private_files INTEGER NOT NULL DEFAULT 0,
            private_folders INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS seen (
            user TEXT PRIMARY KEY,
            outcome TEXT NOT NULL,
            files INTEGER NOT NULL DEFAULT 0,
            folders INTEGER NOT NULL DEFAULT 0,
            time REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS seen_by_time ON seen (time);
        CREATE INDEX IF NOT EXISTS events_by_type ON events (event, category, time);
        -- One user's events (the History list, /al why): without it, each user's look reads them all
        CREATE INDEX IF NOT EXISTS events_by_user ON events (user, category, event, time);
        PRAGMA user_version = 1;
    """

    MAX_REQUESTS = 50  # files remembered per user

    def __init__(self, path):
        self.changes = 0   # counts writes, so lists know when to reload
        self.connection = sqlite3.connect(path, isolation_level=None, timeout=2)

        try:
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA journal_mode = WAL")
            self.connection.execute("PRAGMA synchronous = NORMAL")
            self.connection.executescript(self.SCHEMA)

            # Columns added after the share sizes table first appeared
            columns = {row[1] for row in self.connection.execute("PRAGMA table_info(share_sizes)")}

            for column in ("private_files", "private_folders"):
                if column not in columns:
                    self.connection.execute(
                        "ALTER TABLE share_sizes ADD COLUMN %s INTEGER NOT NULL DEFAULT 0" % column)

            # Notes, kept apart from the reason
            if "note" not in {row[1] for row in self.connection.execute("PRAGMA table_info(bans)")}:
                self.connection.execute("ALTER TABLE bans ADD COLUMN note TEXT NOT NULL DEFAULT ''")

                # A version that put notes in the reason
                for prefix in ("Banned by hand: ", "Banned permanently by hand: "):
                    self.connection.execute(
                        "UPDATE bans SET note = substr(reason, ?), reason = ? WHERE reason LIKE ? || '%'",
                        (len(prefix) + 1, prefix[:-2], prefix))

                # Reasons edited by hand with the old Edit Reason… become notes
                edited = self.connection.execute("""
                    SELECT bans.user, bans.category, bans.reason,
                        (SELECT e.reason FROM events e WHERE e.user = bans.user AND e.category = bans.category
                            AND e.event = 'caught'
                            ORDER BY e.time DESC LIMIT 1) AS caught_reason
                    FROM bans WHERE EXISTS (SELECT 1 FROM events e WHERE e.user = bans.user
                        AND e.category = bans.category AND e.event = 'reason' AND e.reason = bans.reason)
                """).fetchall()

                for user, category, reason, caught_reason in edited:
                    if caught_reason:
                        self.connection.execute(
                            "UPDATE bans SET note = ?, reason = ? WHERE user = ? AND category = ?",
                            (reason, caught_reason, user, category))

                self.connection.execute("UPDATE events SET event = 'note' WHERE event = 'reason'")
        except sqlite3.Error:
            self.connection.close()
            raise

    def close(self):
        self.connection.close()

    def get(self, user, category):
        return self.connection.execute(
            "SELECT * FROM bans WHERE user = ? AND category = ?", (user, category)).fetchone()

    def set_note(self, user, category, note):
        self.changes += 1
        return self.connection.execute(
            "UPDATE bans SET note = ? WHERE user = ? AND category = ?", (note, user, category)).rowcount

    def is_active(self, user, category):
        record = self.get(user, category)
        return record is not None and bool(record["active"])

    def get_active(self, category=None):
        """Active records, soonest unban first and permanent bans last."""
        return self.connection.execute(
            "SELECT bans.*, (SELECT MAX(time) FROM events e WHERE e.user = bans.user "
            "AND e.category = bans.category AND e.event = 'caught') AS banned_at "
            "FROM bans WHERE active AND (? IS NULL OR category = ?) "
            "ORDER BY expires_at IS NULL, expires_at, user", (category, category)).fetchall()

    def get_expired(self, category, now):
        return self.connection.execute(
            "SELECT * FROM bans WHERE active AND category = ? AND expires_at <= ?", (category, now)).fetchall()

    def save(self, user, category, reason, offences, expires_at, banned=True, ignored=True):
        """Saves a ban. A note the user already has is kept."""

        self.changes += 1
        self.connection.execute(
            "INSERT INTO bans (user, category, reason, offences, expires_at, banned, ignored, active) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1) ON CONFLICT (user, category) DO UPDATE SET "
            "reason = excluded.reason, offences = excluded.offences, expires_at = excluded.expires_at, "
            "banned = excluded.banned, ignored = excluded.ignored, active = 1",
            (user, category, reason, offences, expires_at, bool(banned), bool(ignored)))
        self.connection.execute("DELETE FROM ended WHERE user = ? AND category = ?", (user, category))

    def deactivate(self, user, category):
        self.changes += 1
        changed = self.connection.execute(
            "UPDATE bans SET active = 0 WHERE user = ? AND category = ? AND active", (user, category)).rowcount

        if changed:
            self.connection.execute("INSERT OR REPLACE INTO ended VALUES (?, ?, ?)", (user, category, time.time()))

    def remove_old(self, max_age):
        """Delete users whose last ban ended more than max_age seconds ago. Returns how
        many were deleted. They stay included in the total statistics."""

        now = time.time()
        execute = self.connection.execute
        self.changes += 1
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

            # Files of users who are no longer in the database at all
            execute("DELETE FROM requests WHERE user NOT IN (SELECT user FROM bans)")
            execute("DELETE FROM share_sizes WHERE user NOT IN (SELECT user FROM bans)")
            execute("DELETE FROM seen WHERE time < ?", (now - max_age,))

            execute("COMMIT")
        except sqlite3.Error:
            execute("ROLLBACK")
            raise

        if old:
            # Give the freed space back
            execute("VACUUM")

        return len(old)

    def add_requests(self, user, requests):
        """Remember which files a caught user wanted. Keeps the most recent ones."""
        self.changes += 1

        execute = self.connection.execute
        execute("BEGIN")

        try:
            for when, path in requests:
                execute("INSERT OR REPLACE INTO requests VALUES (?, ?, ?)", (user, path, when))

            execute(
                "DELETE FROM requests WHERE user = ? AND path NOT IN "
                "(SELECT path FROM requests WHERE user = ? ORDER BY time DESC LIMIT ?)",
                (user, user, self.MAX_REQUESTS))
            execute("COMMIT")
        except sqlite3.Error:
            execute("ROLLBACK")
            raise

    def save_outcome(self, user, outcome, files, folders):
        """The latest result of checking a user, for the statistics."""
        self.changes += 1
        self.connection.execute("INSERT OR REPLACE INTO seen VALUES (?, ?, ?, ?, ?)",
                                (user, outcome, files, folders, time.time()))

    def get_outcome_counts(self, since):
        return dict(self.connection.execute(
            "SELECT outcome, COUNT(*) FROM seen WHERE time >= ? GROUP BY outcome", (since,)).fetchall())

    def share_pattern_query(self, outcomes, times):
        """Share counts that at least this many users had (1 or less = all)."""

        query = ("SELECT files, folders, COUNT(*) AS users FROM seen WHERE time >= ? AND outcome IN (%s) "
                 "GROUP BY files, folders" % ", ".join("?" * len(outcomes)))

        if times > 1:
            query += " HAVING COUNT(*) >= ?"
            return query, (times,)

        return query, ()

    def get_share_patterns(self, since, outcomes, limit=10, times=1):
        """Most common (files, folders, users) among users with these outcomes, optionally
        only the share counts that at least this many users had."""

        query, having = self.share_pattern_query(outcomes, times)
        return self.connection.execute(query + " ORDER BY users DESC, files LIMIT ?",
                                       (since, *outcomes, *having, limit)).fetchall()

    def count_share_patterns(self, since, outcomes, times=1):
        query, having = self.share_pattern_query(outcomes, times)
        return self.connection.execute("SELECT COUNT(*) FROM (%s)" % query, (since, *outcomes, *having)).fetchone()[0]

    def clear_outcomes(self):
        self.changes += 1
        self.connection.execute("DELETE FROM seen")

    def save_share_size(self, user, size, files, folders, private_files=0, private_folders=0):
        """size, files and folders are the public part. Locked folders only count as private."""
        self.changes += 1
        self.connection.execute(
            "INSERT OR REPLACE INTO share_sizes (user, size, files, folders, time, private_files, private_folders) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user, size, files, folders, time.time(), private_files, private_folders))

    def get_share_sizes(self, users):
        """{user: row with size, files, folders and time}, for users whose share list was seen."""

        found = {}
        users = list(users)

        for start in range(0, len(users), 500):
            batch = users[start:start + 500]

            for row in self.connection.execute(
                    "SELECT * FROM share_sizes WHERE user IN (%s)" % ", ".join("?" * len(batch)), batch):
                found[row["user"]] = row

        return found

    def get_requests(self, users):
        """{user: [path, ...]}, most recent first."""

        found = {}
        users = list(users)

        # In batches, SQLite limits the number of values in one query
        for start in range(0, len(users), 500):
            batch = users[start:start + 500]

            for row in self.connection.execute(
                    "SELECT user, path FROM requests WHERE user IN (%s) ORDER BY time DESC, path"
                    % ", ".join("?" * len(batch)), batch):
                found.setdefault(row["user"], []).append(row["path"])

        return found

    def get_history(self):
        """Every user in the database, most recent activity first."""

        return self.connection.execute("""
            SELECT bans.*,
                (SELECT COUNT(*) FROM events e
                 WHERE e.user = bans.user AND e.category = bans.category AND e.event = 'caught') AS times,
                (SELECT MAX(time) FROM events e
                 WHERE e.user = bans.user AND e.category = bans.category AND e.event = 'caught') AS last_caught,
                (SELECT time FROM events e
                 WHERE e.user = bans.user AND e.category = bans.category AND e.event = 'unbanned'
                 ORDER BY time DESC, rowid DESC LIMIT 1) AS unbanned_at,
                (SELECT reason FROM events e
                 WHERE e.user = bans.user AND e.category = bans.category AND e.event = 'unbanned'
                 ORDER BY time DESC, rowid DESC LIMIT 1) AS unban_reason,
                (SELECT MAX(time) FROM events e
                 WHERE e.user = bans.user AND e.category = bans.category AND e.event = 'reformed') AS reformed_at,
                (SELECT outcome FROM seen s WHERE s.user = bans.user) AS seen_outcome,
                (SELECT time FROM seen s WHERE s.user = bans.user) AS seen_at,
                ended.time AS ended_at
            FROM bans LEFT JOIN ended USING (user, category)
            ORDER BY MAX(COALESCE(last_caught, 0), COALESCE(ended_at, 0)) DESC, user
        """).fetchall()

    def get_events(self, user, limit=20):
        return self.connection.execute(
            "SELECT * FROM events WHERE user = ? ORDER BY time DESC, rowid DESC LIMIT ?", (user, limit)).fetchall()

    def reset_offences(self, user, category):
        self.changes += 1
        self.connection.execute(
            "UPDATE bans SET offences = 0 WHERE user = ? AND category = ?", (user, category))

    def add_event(self, user, category, event, reason="", when=None):
        self.changes += 1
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


def share_list_folders(msg):
    """(public folders, private folders) of a share list, each [(folder path, files)]:
    list and privatelist up to Nicotine+ 3.3, public_folders and private_folders from 3.4."""

    if hasattr(msg, "public_folders"):
        return msg.public_folders or [], getattr(msg, "private_folders", None) or []

    return msg.list or [], getattr(msg, "privatelist", None) or []


FOLDER_PATTERN_PREFIX = "re:"


def folder_rules(names):
    """The folder structure entries as (label, matcher), and the ones skipped as (entry, why).
    A plain entry is a folder name, matched whole against each part of the path, not
    case-sensitive. An entry starting with "re:" is a regular expression searched in the whole
    path (with / between folders), not case-sensitive."""

    rules, skipped = [], []

    for entry in names:
        entry = str(entry or "").strip()

        if not entry:
            continue

        if entry.lower().startswith(FOLDER_PATTERN_PREFIX):
            pattern = entry[len(FOLDER_PATTERN_PREFIX):].strip()

            try:
                regex = re.compile(pattern, re.IGNORECASE)
            except re.error as error:
                skipped.append((entry, "isn't a valid regular expression (%s)" % error))
                continue

            if not pattern or regex.search(""):
                # e.g. ".*" would match every share
                skipped.append((entry, "matches every folder"))
                continue

            rules.append((entry, lambda path, _parts, regex=regex: regex.search(path) is not None))
        else:
            name = entry.lower()
            rules.append((entry, lambda _path, parts, name=name: name in parts))

    return rules, skipped


def downloads_share(folders, names):
    """How much of a share list is in the blocked folder structures: (fraction of its files,
    the entry that matched most files). See folder_rules for how entries match, e.g.
    "Soulseek Downloads\\complete\\Artist\\Album" matches "complete" and "re:/complete/"."""

    rules, _skipped = folder_rules(names)
    total = inside = 0
    found = {}

    for folder_path, files in folders:
        count = len(files)
        total += count
        parts = [part.strip() for part in re.split(r"[\\/]", folder_path or "") if part.strip()]
        path = "/".join(parts)
        lowered = {part.lower() for part in parts}
        match = next((label for label, matches in rules if matches(path, lowered)), None)

        if match is not None:
            inside += count
            found[match] = found.get(match, 0) + count

    if not total or not inside:
        return 0.0, None

    return inside / total, max(found, key=found.get)


def file_size(entry):
    """Size of a file in a share list: a tuple (code, path, size, ...) up to Nicotine+ 3.3,
    a SharedFile from 3.4."""

    if isinstance(entry, (tuple, list)):
        return entry[2] or 0

    return getattr(entry, "size", 0) or 0


def dialog_plugin(dialog):
    """Which plugin a settings window shows: plugin_id up to Nicotine+ 3.3, plugin_name from 3.4."""
    return getattr(dialog, "plugin_id", None) or getattr(dialog, "plugin_name", None)




# Settings sections and size #
#
# Anti-Leecher's settings already have pages with a side menu. Its window opens 40% bigger
# than it used to (900 x 640), but fits the screen.

SCREEN_SHARE = 0.9          # a settings window takes at most this much of the screen


def screen_size():
    """(width, height) of the first screen, or None."""

    try:
        from gi.repository import Gdk
        display = Gdk.Display.get_default()

        if display is None:
            return None

        if hasattr(display, "get_monitors"):      # GTK 4
            monitors = display.get_monitors()
            monitor = monitors.get_item(0) if monitors.get_n_items() else None
        else:
            monitor = display.get_primary_monitor() or display.get_monitor(0)

        if monitor is None:
            return None

        area = monitor.get_geometry()
        return area.width, area.height
    except Exception:
        return None


def fit_screen(width, height):
    size = screen_size()

    if size and size[0] > 0 and size[1] > 0:
        width = min(width, int(size[0] * SCREEN_SHARE))
        height = min(height, int(size[1] * SCREEN_SHARE))

    return width, height


def section_add(box, widget):
    # GTK 4 / GTK 3
    (box.append if hasattr(box, "append") else box.add)(widget)


def settings_window_buttons(dialog, expanders=()):
    """A row with Hide all sections / Show all sections and Full size / Normal size."""

    from gi.repository import Gtk

    row = Gtk.Box(spacing=6, halign=Gtk.Align.END, visible=True)

    if expanders:
        fold = Gtk.Button(visible=True)

        def update_fold(*_args):
            fold.set_label("Hide all sections" if any(expander.get_expanded() for expander in expanders)
                           else "Show all sections")

        def on_fold(_button):
            show = not any(expander.get_expanded() for expander in expanders)

            for expander in expanders:
                expander.set_expanded(show)

        fold.connect("clicked", on_fold)

        for expander in expanders:
            expander.connect("notify::expanded", update_fold)

        update_fold()
        section_add(row, fold)

    window = getattr(dialog, "widget", None)

    if window is not None and hasattr(window, "maximize"):
        size = Gtk.Button(visible=True)

        def update_size(*_args):
            size.set_label("⤡ Normal size" if window.is_maximized() else "⤢ Full size")

        def on_size(_button):
            if window.is_maximized():
                window.unmaximize()
            else:
                window.maximize()

        size.connect("clicked", on_size)
        # One window shows every plugin's settings: drop the last button's watcher
        old = getattr(dialog, "plugin_size_watcher", None)

        if old is not None:
            try:
                window.disconnect(old)
            except Exception:
                pass

        try:
            dialog.plugin_size_watcher = window.connect(
                "notify::maximized" if Gtk.get_major_version() >= 4 else "notify::is-maximized", update_size)
        except Exception:
            pass

        update_size()
        section_add(row, size)

    return row


def uncap_settings_window(dialog):
    """Nicotine+ shrinks a settings window to fit the Preferences window behind it. For these
    plugins (and names in the window class's plugin_uncapped_names) it keeps the size they
    gave it. Put once on the shared window; other plugins' settings are shrunk as before."""

    original = getattr(dialog, "_resize_dialog", None)

    if original is None or getattr(dialog, "plugin_uncapped", False):
        return

    def resize_dialog(*args, **kwargs):
        result = original(*args, **kwargs)
        name = dialog_plugin(dialog)
        dialog_class = type(dialog)
        ours = name in (getattr(dialog_class, "plugin_window_sizes", None) or {}) \
            or name in (getattr(dialog_class, "plugin_uncapped_names", None) or ())
        window = getattr(dialog, "widget", None)

        if ours and window is not None and not window.get_visible() and dialog.default_width:
            window.set_default_size(dialog.default_width, dialog.default_height)

        return result

    try:
        dialog._resize_dialog = resize_dialog   # pylint: disable=protected-access
        dialog.plugin_uncapped = True
    except AttributeError:
        pass


def dialog_options(dialog):
    """The option descriptions a settings dialog shows (plugin_settings up to 3.3,
    plugin_metasettings from 3.4)."""
    return getattr(dialog, "plugin_settings", None) or getattr(dialog, "plugin_metasettings", None) or {}


def find_application():
    """The running Nicotine+ window application, or None (headless mode)."""

    module = sys.modules.get("pynicotine.gtkgui.application")

    if module is None:
        return None

    return next(
        (owner for callbacks in events._callbacks.values()  # pylint: disable=protected-access
         for owner in (getattr(callback, "__self__", None) for callback in callbacks)
         if isinstance(owner, module.Application)), None
    )


def dialog_owner(dialog_class, parent):
    """Who owns a Nicotine+ dialog or file chooser, as the keyword its class expects: the
    window as parent= up to Nicotine+ 3.3, the application as application= from 3.4
    (passing parent= there crashes Nicotine+ with a TypeError)."""

    for klass in inspect.getmro(dialog_class):
        init = klass.__dict__.get("__init__")

        if init is None:
            continue

        try:
            parameters = inspect.signature(init).parameters
        except (TypeError, ValueError):
            continue

        if "application" in parameters:
            return {"application": find_application() or getattr(parent, "application", None)}

        if "parent" in parameters:
            return {"parent": parent}

        # OptionDialog and EntryDialog take *args, **kwargs: their base class decides

    return {"parent": parent}


SNAPSHOT_AREA = None    # the widget class snapshot_area() makes, once


def snapshot_area_class():
    from gi.repository import GObject, Gdk, Graphene, Gsk, Gtk

    # A new type name if it's taken: the plugin can be loaded again in the same Nicotine+
    name, number = "AntiLeecherSnapshotArea", 1

    while True:
        try:
            GObject.type_from_name(name)
        except RuntimeError:
            break                       # not taken

        number += 1
        name = "AntiLeecherSnapshotArea%d" % number

    # A class statement: type() would skip PyGObject's set-up and do_snapshot never runs
    class SnapshotArea(Gtk.Widget):
        __gtype_name__ = name

        def do_snapshot(self, snapshot):
            height = self.get_height()

            for x, width, color, start, end in self.draw(self.get_width(), height):
                # Keep the struct, not what init() returns: that can be a copy of freed memory
                rect = Graphene.Rect()
                rect.init(x, 0, width, height)
                rgba = Gdk.RGBA()
                rgba.parse(color)

                if not start and not end:
                    snapshot.append_color(rgba, rect)
                    continue

                corner = [Graphene.Size() for _radius in (start, end)]

                for size, radius in zip(corner, (start, end)):
                    size.init(radius, radius)

                rounded = Gsk.RoundedRect()
                rounded.init(rect, corner[0], corner[1], corner[1], corner[0])
                snapshot.push_rounded_clip(rounded)
                snapshot.append_color(rgba, rect)
                snapshot.pop()

    return SnapshotArea


def snapshot_area(draw):
    """GTK 4: a widget that draws itself with GTK's own snapshot API, not cairo. A drawing
    function would get a cairo context, and some builds can't hand one to Python (Nicotine+
    3.4 on Windows: "Couldn't find foreign struct converter for 'cairo.Context'", and
    Nicotine+ quits). draw(width, height) returns [(x, width, "#rrggbb", radius at the
    start, radius at the end)]: full-height rectangles, with rounded ends if asked."""

    global SNAPSHOT_AREA

    if SNAPSHOT_AREA is None:
        SNAPSHOT_AREA = snapshot_area_class()

    area = SNAPSHOT_AREA()
    area.draw = draw
    return area


def add(box, widget):
    # GTK 4 / GTK 3
    (box.append if hasattr(box, "append") else box.add)(widget)


LIST_CSS = (b"label.al-banned { color: #e5534b; font-weight: bold; }"
            b"label.al-timed { color: #d4a72c; }"
            b"label.al-free { color: #57ab5a; }"
            b"label.al-grey { color: #768390; }"
            b"label.al-name-banned { color: #f47067; }"
            b"label.al-name-timed { color: #daaa3f; }"
            b"label.al-name-free { color: #8ddb8c; }"
            b"label.al-name-grey { color: #768390; }"
            # Why someone was caught: the Statistics page's colours
            b"label.al-why-leecher { color: #e76624; }"
            b"label.al-why-private { color: #00a888; }"
            b"label.al-why-spoofed { color: #d28e05; }"
            b"label.al-why-suspicious { color: #e24d8b; }"
            b"label.al-why-bot { color: #0aac23; }"
            b"label.al-why-slow { color: #b083f0; }"
            b"label.al-why-trader { color: #6cb6ff; }"
            b"row:selected label.al-colour { color: inherit; }"
            b"button.al-menu-item { padding: 4px 10px; }")
list_css_provider = None


def list_style(widget, css_class):
    """Gives a widget one of the tab's styles (LIST_CSS); only looks, never stops the tab."""
    global list_css_provider

    try:
        from gi.repository import Gdk, Gtk

        if list_css_provider is None:
            list_css_provider = Gtk.CssProvider()

            try:
                list_css_provider.load_from_data(LIST_CSS)
            except TypeError:
                list_css_provider.load_from_data(LIST_CSS, -1)

            if Gtk.get_major_version() >= 4:
                Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), list_css_provider, 600)
            else:
                Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), list_css_provider, 600)

        widget.get_style_context().add_class(css_class)
    except Exception:
        pass


def restyle(widget, prefix, style):
    """Swaps a widget's style starting with prefix for prefix + style (none: no colour)."""

    old = getattr(widget, "al_style", None)

    if old == style:
        return

    if old:
        widget.get_style_context().remove_class(prefix + old)

    if style:
        list_style(widget, prefix + style)
        list_style(widget, "al-colour")

    widget.al_style = style


def status_style(text):
    """The colour of a status: red banned, amber banned for a while, green free, grey paused."""

    raw = text or ""
    text = raw.lower()

    if "🚫" in raw or text.startswith("blocked by you"):
        return "banned"

    if "⚠️" in raw:
        return "grey"

    if text.startswith(("permanently banned", "banned now", "blocked")):
        return "banned"

    if text.startswith(("unban at", "banned until")):
        return "timed"

    if text.startswith(("paused", "ban ended")) or "ended" in text:
        return "grey"

    if text.startswith(("unbanned", "not banned")) or "sharing now" in text:
        return "free"

    return None


def reason_style(text):
    """Why someone was caught, as the Statistics page colours it."""

    text = (text or "").lower()

    for word, style in (("trader", "trader"), ("spoof", "spoofed"), ("private", "private"), ("suspicious", "suspicious"),
                        ("bot", "bot"), ("slow", "slow"), ("speed", "slow")):
        if word in text:
            return style

    return "leecher" if text else None


class UserList:
    """List of users with a search box, Ctrl/Shift selection and Nicotine+'s user menu
    on right-click. Rows are only added and removed when something changes, so the
    selection and keyboard focus are kept."""

    SEARCH_TEXT = "Search…"

    def __init__(self, plugin, parent, application):
        from gi.repository import Gtk

        self.plugin = plugin
        self.parent = parent    # window that owns the questions
        self.application = application
        self.keys = None        # what the rows show, apart from the time
        self.rows = {}          # key -> (list box row, extra)
        self.popup_menu = None
        self.menu_users = []

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=True)
        self.heading = Gtk.Label(xalign=0, wrap=True, visible=True)
        self.summary = Gtk.Label(xalign=0, wrap=True, visible=True)
        self.summary.get_style_context().add_class("dim-label")
        self.search_entry = Gtk.SearchEntry(placeholder_text=self.SEARCH_TEXT, hexpand=True, visible=True)
        self.search_entry.connect("search-changed", lambda *_args: self.refresh(force=True))

        # Without single click activation, Ctrl and Shift click select several rows like elsewhere
        self.list_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.MULTIPLE, activate_on_single_click=False,
                                    visible=True)
        # Nicotine+'s right-click menu attaches to the nearest Gtk.Box above the list and points
        # at the click as measured in the list. This box scrolls with the list, so the two match:
        # without it the menu was attached outside the scrolled area, and didn't open for rows
        # you had to scroll down to.
        self.list_holder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(self.list_holder, self.list_box)
        self.scrolled_window = Gtk.ScrolledWindow(
            child=self.list_holder, hexpand=True, vexpand=True, min_content_height=125,
            hscrollbar_policy=Gtk.PolicyType.NEVER, visible=True
        )

        try:
            self.create_menu()
        except Exception as error:
            # The list works without it
            plugin.log("Right-click menu isn't available: %s", error)

        try:
            self.add_shortcuts()
        except Exception as error:
            plugin.log("Keyboard shortcuts aren't available: %s", error)

    def add_shortcuts(self):
        """Ctrl+F: the search box. Ctrl+B: Ban a User…. On the list: Delete unbans or unblocks
        the selected (asking first); Ctrl+A selects all, as before."""

        from gi.repository import Gtk

        if Gtk.get_major_version() < 4:
            return

        def shortcut(controller, keys, callback):
            controller.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(keys),
                                                 action=Gtk.CallbackAction.new(lambda *_args: callback() or True)))

        page = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        shortcut(page, "<Control>f", lambda: self.search_entry.grab_focus())
        shortcut(page, "<Control>b", lambda: self.on_ban_user(None))
        self.widget.add_controller(page)
        rows = Gtk.ShortcutController()
        shortcut(rows, "Delete", lambda: self.on_delete_key())
        self.list_box.add_controller(rows)

    def on_delete_key(self):
        """Delete on the list: nothing here (the ban list unbans, IP blocks unblock)."""

    def ask_then(self, title, message, callback):
        from pynicotine.gtkgui.widgets.dialogs import OptionDialog

        OptionDialog(
            **dialog_owner(OptionDialog, self.parent),
            title=title, message=message, destructive_response_id="ok",
            callback=lambda *_args: callback() if self.plugin.database is not None else None
        ).present()

    # Search #

    def get_search_text(self):
        return self.search_entry.get_text().strip().lower()

    @staticmethod
    def matches(text, fields):
        return not text or any(text in (field or "").lower() for field in fields)

    # Rows #

    def get_selected_users(self):
        return list(dict.fromkeys(self.keys[row.get_index()][0] for row in self.list_box.get_selected_rows()))

    def update_rows(self, keys):
        old_keys = self.keys or []
        wanted = set(keys)
        kept = [key for key in old_keys if key in wanted]

        if kept != [key for key in keys if key in self.rows]:
            # The order changed, start over
            for row, _extra in self.rows.values():
                self.list_box.remove(row)

            self.rows.clear()

        for key in old_keys:
            if key not in wanted and key in self.rows:
                self.list_box.remove(self.rows.pop(key)[0])

        for index, key in enumerate(keys):
            if key not in self.rows:
                self.rows[key] = self.create_row(key)
                self.list_box.insert(self.rows[key][0], index)

        self.keys = keys

    COLOUR_REASON = True        # the first line under a name says why they were caught

    @staticmethod
    def colour_status(status, text=None):
        """Colours a row's status and name by what the status says."""

        style = status_style(text if text is not None else status.get_label())
        restyle(status, "al-", style)

        if getattr(status, "al_name", None) is not None:
            restyle(status.al_name, "al-name-", style)

    def build_row(self, user, lines, tooltip=None, status_text=None, note=None):
        """Row with the name, dimmed lines below it, and on the right an optional status
        with the user's note under it."""

        from gi.repository import Gtk, Pango

        box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10, visible=True)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, visible=True)
        name = Gtk.Label(label=user, xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=True)
        add(details, name)
        line_labels = []

        for number, line in enumerate(lines):
            if line:
                label = Gtk.Label(label=line, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, visible=True)

                if number == 0 and self.COLOUR_REASON:
                    restyle(label, "al-why-", reason_style(line))     # why they were caught
                else:
                    label.get_style_context().add_class("dim-label")

                add(details, label)
                line_labels.append(label)

        status = Gtk.Label(label=status_text or "", xalign=1, visible=True)
        status.al_name = name
        status.al_lines = line_labels
        self.colour_status(status)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, visible=True)
        add(right, status)

        if note:
            note_label = Gtk.Label(label=note, xalign=1, ellipsize=Pango.EllipsizeMode.END, max_width_chars=40,
                                   visible=True)
            note_label.get_style_context().add_class("dim-label")
            note_label.set_tooltip_text(note)
            add(right, note_label)

        add(box, details)
        add(box, right)

        if tooltip:
            box.set_tooltip_text(tooltip)

        return Gtk.ListBoxRow(child=box, visible=True), status

    def wanted_line(self, paths):
        if not paths:
            return None

        more = " (+%d more)" % (len(paths) - 1) if len(paths) > 1 else ""
        return "Wanted: %s%s" % (self.plugin.short_path(paths[0]), more)

    # Filters #

    def saved_choice(self, name, valid, default):
        value = self.plugin.settings.get(name, default)
        return value if value in valid else default

    def save_choice(self, name, value):
        self.plugin.settings[name] = value

    @staticmethod
    def create_combo(box, label, items, active_id, callback):
        from gi.repository import Gtk

        combo = Gtk.ComboBoxText(visible=True)

        for item_id, item_label in items:
            combo.append(item_id, item_label)

        combo.set_active_id(active_id)
        combo.connect("changed", callback)

        add(box, Gtk.Label(label=label, visible=True))
        add(box, combo)
        return combo

    # Right-click menu #

    def create_menu(self):
        from pynicotine.gtkgui.widgets.popupmenu import UserPopupMenu

        self.popup_menu = UserPopupMenu(self.application, parent=self.list_box, callback=self.on_popup_menu)
        self.popup_menu.add_items(
            ("", None),
            ("#" + "Recheck", self.on_menu_recheck),
            ("#" + "Ban as Leecher…", self.on_menu_ban_as_leecher),
            ("#" + "Add or Edit Note…", self.on_menu_edit_note),
            ("#" + "Ban Permanently", self.on_menu_ban_permanently),
            ("#" + "Unban", self.on_menu_unban),
            ("#" + "Add to Never Ban List", self.on_menu_never_ban)
        )

    def get_row_under_pointer(self):
        gesture = getattr(self.popup_menu, "gesture_click", None)

        if gesture is not None:
            found, _pos_x, pos_y = gesture.get_point(None)

            if found:
                return self.list_box.get_row_at_y(int(pos_y))

        # Opened with the keyboard
        focused = self.list_box.get_focus_child()
        return focused if focused is not None else next(iter(self.list_box.get_selected_rows()), None)

    def on_popup_menu(self, menu, _widget):
        row = self.get_row_under_pointer()

        if row is None or self.keys is None or row.get_index() >= len(self.keys):
            menu.set_user(None)
            self.menu_users = []
            return

        if not row.is_selected():
            # Like file managers: right-clicking outside the selection selects only that row
            self.list_box.unselect_all()
            self.list_box.select_row(row)

        user = self.keys[row.get_index()][0]
        self.menu_users = self.get_selected_users() or [user]

        menu.set_user(user)

        try:
            menu.toggle_user_items()
        except KeyError:
            # Nicotine+ 3.4 dev adds the submenu as "Plugin A_ctions" but looks it up as
            # "P_lugin Actions". The ban/ignore items are already set by then, so carry on.
            menu.editing = False

        plugin = self.plugin
        menu.actions["Recheck"].set_enabled(plugin.share_list_hooked)
        has_record = any(plugin.get_reason_record(name) is not None for name in self.menu_users)
        menu.actions["Add or Edit Note…"].set_enabled(has_record)
        menu.actions["Ban Permanently"].set_enabled(
            not all(plugin.is_permanently_banned(name) for name in self.menu_users))
        menu.actions["Unban"].set_enabled(any(plugin.is_banned_by_plugin(name) for name in self.menu_users))
        menu.actions["Add to Never Ban List"].set_enabled(
            not all(plugin.is_never_ban(name) for name in self.menu_users))

    def on_menu_recheck(self, *_args):
        self.plugin.recheck_users(self.menu_users)

    def on_menu_edit_note(self, *_args):
        from pynicotine.gtkgui.widgets.dialogs import EntryDialog

        users = [user for user in self.menu_users if self.plugin.get_reason_record(user) is not None]

        if not users:
            return

        record = self.plugin.get_reason_record(users[0])
        who = users[0] if len(users) == 1 else "these %d users" % len(users)

        EntryDialog(
            **dialog_owner(EntryDialog, self.parent),
            title="Note",
            message="Note for %s, shown under their status on the right. Leave it empty to remove it." % who,
            default=record["note"],
            action_button_label="_Save",
            callback=self.on_edit_note_response,
            callback_data=users
        ).present()

    def on_edit_note_response(self, dialog, _response_id, users):
        note = dialog.get_entry_value()

        for user in users:
            self.plugin.set_note(user, note)

    def on_menu_ban_as_leecher(self, *_args):
        self.on_ban_user(None, self.menu_users)

    # "Ban a User…" button #

    def create_ban_button(self):
        from gi.repository import Gtk

        button = Gtk.Button(label="Ban a User…", visible=True)
        button.set_tooltip_text("Ban someone by name, the same way as a caught leecher")
        button.get_style_context().add_class("flat")
        button.connect("clicked", self.on_ban_user)
        return button

    def on_ban_user(self, _button, users=()):
        from pynicotine.gtkgui.widgets.dialogs import EntryDialog

        plugin = self.plugin
        choices = plugin.get_ban_choices()
        labels = dict(choices)
        dialog = EntryDialog(
            **dialog_owner(EntryDialog, self.parent),
            title="Ban a User",
            message="Who do you want to ban, and which ban should it be? Their next ban is picked for "
                    "you. Choosing a ban for someone who is already banned changes their ban. To ban "
                    "several people the same way, separate their names with commas. A note is shown "
                    "under their status.",
            default=", ".join(users),
            use_second_entry=True,
            second_entry_editable=False,
            second_droplist=[label for _choice, label in choices],
            second_default=labels[plugin.get_next_ban_choice(users)],
            action_button_label="_Ban",
            callback=self.on_ban_user_response,
            callback_data=dict((label, choice) for choice, label in choices)
        )

        def on_name_changed(entry):
            names = [name.strip() for name in entry.get_text().split(",") if name.strip()]
            dialog.second_entry_combobox.set_text(labels[plugin.get_next_ban_choice(names)])

        dialog.entry_combobox.connect("changed", on_name_changed)

        # Optional note, shown as the reason in the lists
        from gi.repository import Gtk

        dialog.note_entry = Gtk.Entry(
            placeholder_text="Note (optional), e.g. alt account of someone", max_length=self.plugin.MAX_NOTE_LENGTH,
            activates_default=True, visible=True)
        add(dialog.entry_container, dialog.note_entry)
        dialog.present()

    def on_ban_user_response(self, dialog, _response_id, choices):
        choice = choices.get(dialog.get_second_entry_value(), self.plugin.NEXT_BAN)
        note_entry = getattr(dialog, "note_entry", None)
        note = note_entry.get_text() if note_entry is not None else ""

        for user in dialog.get_entry_value().split(","):
            if user.strip():
                self.plugin.ban_as_leecher(user, choice, note)

    def on_menu_ban_permanently(self, *_args):
        self.plugin.ban_permanently(self.menu_users)

    def on_menu_unban(self, *_args):
        self.plugin.unban_users(self.menu_users, self.plugin.settings["never_ban_removed"])

    def on_menu_never_ban(self, *_args):
        self.plugin.add_never_ban(self.menu_users)


class BanListView(UserList):
    """Users banned by the plugin right now, with countdowns, statistics, a filter and unban
    buttons. Shown in the main window tab and on the detected users page of the settings."""

    def __init__(self, plugin, parent, application):
        from gi.repository import Gtk

        super().__init__(plugin, parent, application)

        # Remembered between restarts
        self.sizes = None       # (database changes, {user: share size row})
        self.ban_filter = self.saved_choice(
            "list_filter", [item[0] for item in plugin.BAN_FILTERS], "all")
        # 0: any, otherwise 1st, 2nd… ban (the last choice includes higher ones)
        self.ban_number = self.saved_choice(
            "list_ban_number", [item[0] for item in plugin.BAN_NUMBERS], 0)
        self.reason = self.saved_choice(
            "list_reason", [item[0] for item in plugin.REASON_FILTERS], "all")
        self.sort_order = self.saved_choice(
            "list_sort", [item[0] for item in plugin.BAN_SORT_ORDERS], "unban")
        self.requests = None    # (database version, {user: [path, ...]})
        self.search_entry.set_placeholder_text("Search names, reasons or files…")

        self.scrolled_window.get_style_context().add_class("border-bottom")

        buttons = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, visible=True)
        self.unban_selected = Gtk.Button(label="Unban Selected", sensitive=False, visible=True)
        self.unban_selected.connect("clicked", self.on_unban_selected)
        self.unban_all = Gtk.Button(label="Unban All…", visible=True)
        self.unban_all.connect("clicked", self.on_unban_all)

        self.unban_selected.get_style_context().add_class("flat")
        add(buttons, self.unban_selected)
        # Used now and then, some can't be undone: out of the way in one menu
        self.more_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, visible=True)
        self.more_popover = Gtk.Popover()
        (self.more_popover.set_child if hasattr(self.more_popover, "set_child") else self.more_popover.add)(
            self.more_box)
        self.more_button = Gtk.MenuButton(label="⋯ More", visible=True, popover=self.more_popover,
                                          tooltip_text="Unban everyone shown, back up, reset")
        self.more_button.get_style_context().add_class("flat")
        add(buttons, self.more_button)
        self.add_more_button(self.unban_all)

        add(buttons, Gtk.Box(hexpand=True, visible=True))
        add(buttons, self.create_ban_button())

        self.list_box.connect(
            "selected-rows-changed",
            lambda box: self.unban_selected.set_sensitive(bool(box.get_selected_rows())))

        filter_box = Gtk.Box(spacing=18, visible=True)
        radio_class = Gtk.CheckButton if Gtk.get_major_version() >= 4 else Gtk.RadioButton
        self.radios = {}

        for ban_filter, label, _unban_label in plugin.BAN_FILTERS:
            radio = radio_class(group=next(iter(self.radios.values()), None), label=label, visible=True)
            radio.set_active(ban_filter == self.ban_filter)
            radio.connect("toggled", self.on_ban_filter, ban_filter)
            self.radios[ban_filter] = radio
            add(filter_box, radio)

        combo_box = Gtk.Box(spacing=12, visible=True)
        self.ban_number_combo = self.create_combo(
            combo_box, "Ban:", [(str(number), label) for number, label in plugin.BAN_NUMBERS],
            str(self.ban_number), self.on_ban_number)
        self.create_combo(combo_box, "Reason:", plugin.REASON_FILTERS, self.reason, self.on_reason)
        self.sort_combo = self.create_combo(
            combo_box, "Sort by:", plugin.BAN_SORT_ORDERS, self.sort_order, self.on_sort_order)

        frame_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(frame_box, self.scrolled_window)
        add(frame_box, buttons)

        for widget in (self.heading, self.summary, self.search_entry, filter_box, combo_box,
                       Gtk.Frame(child=frame_box, visible=True)):
            add(self.widget, widget)

        self.refresh(force=True)

    def on_ban_number(self, combo):
        self.ban_number = int(combo.get_active_id() or 0)
        self.save_choice("list_ban_number", self.ban_number)
        self.refresh(force=True)

    def on_reason(self, combo):
        self.reason = combo.get_active_id() or "all"
        self.save_choice("list_reason", self.reason)
        self.refresh(force=True)

    def on_sort_order(self, combo):
        self.sort_order = combo.get_active_id() or "unban"
        self.save_choice("list_sort", self.sort_order)
        self.refresh(force=True)

    def get_filtered_records(self, all_records):
        """Records that match the Timer/Permanent filter and the ban number, before the search."""

        records = self.plugin.filter_bans(all_records, self.ban_filter)

        if self.ban_number:
            last = self.plugin.BAN_NUMBERS[-1][0]
            records = [record for record in records
                       if (max(record["offences"], 1) >= last if self.ban_number == last
                           else max(record["offences"], 1) == self.ban_number)]

        if self.reason != "all":
            records = [record for record in records if self.plugin.reason_kind(record) == self.reason]

        return records

    def sort_records(self, records):
        order = self.sort_order
        never = float("inf")

        if order == "newest":
            return sorted(records, key=lambda record: -(record["banned_at"] or -never))
        if order == "oldest":
            return sorted(records, key=lambda record: record["banned_at"] or never)
        if order == "most_left":
            # Permanent bans first, then the longest wait
            return sorted(records, key=lambda record: -(record["expires_at"] or never))
        if order == "most_bans":
            return sorted(records, key=lambda record: (-record["offences"], record["user"].casefold()))
        if order == "name":
            return sorted(records, key=lambda record: record["user"].casefold())

        # Soonest unban first, permanent bans last, as the database returns them
        return records

    def on_ban_filter(self, button, ban_filter):
        # Also called for the button that was turned off
        if button.get_active():
            self.ban_filter = ban_filter
            self.save_choice("list_filter", ban_filter)
            self.refresh(force=True)

    def add_more_button(self, button):
        """Puts a button in the ⋯ More menu (flat, its words on the left)."""

        if hasattr(button, "set_has_frame"):
            button.set_has_frame(False)

        label = button.get_child()

        if hasattr(label, "set_xalign"):
            label.set_xalign(0)

        list_style(button, "al-menu-item")
        button.connect("clicked", lambda *_args: self.more_popover.popdown())
        add(self.more_box, button)

    def add_more_item(self, label, callback):
        from gi.repository import Gtk

        button = Gtk.Button(label=label, visible=True)
        button.connect("clicked", lambda *_args: callback())
        self.add_more_button(button)
        return button

    def on_delete_key(self):
        users = self.get_selected_users()

        if users:
            self.ask_then("Unban", "Unban %s?" % (users[0] if len(users) == 1 else "%d users" % len(users)),
                          lambda: self.on_unban_selected(None))

    def on_unban_selected(self, _button):
        plugin = self.plugin
        plugin.unban_users(self.get_selected_users(), plugin.settings["never_ban_removed"])

    def on_unban_all(self, _button):
        from pynicotine.gtkgui.widgets.dialogs import OptionDialog

        plugin = self.plugin
        users = {record["user"] for record in self.get_filtered_records(plugin.database.get_active())}
        message = "Unban all %d users banned by this plugin, and clear the detected leechers list?"

        if self.get_search_text():
            # Only the users that are shown
            users = {key[0] for key in self.keys or ()}
            message = "Unban the %d users that match the search?"
        elif self.ban_number or self.reason != "all":
            message = "Unban the %d users shown?"
        elif self.ban_filter == "all":
            users.update(plugin.settings["detected_leechers"])
        elif self.ban_filter == "timed":
            message = "Unban the %d users whose ban has a timer? Permanent bans are kept."
        else:
            message = "Unban the %d permanently banned users? Bans with a timer are kept."

        if not users:
            return

        OptionDialog(
            **dialog_owner(OptionDialog, self.parent),
            title="Unban All",
            message=message % len(users),
            destructive_response_id="ok",
            callback=self.on_unban_all_response,
            callback_data=sorted(users)
        ).present()

    def on_unban_all_response(self, _dialog, _response_id, users):
        # The plugin may have been turned off while the question was open
        if self.plugin.database is not None:
            self.plugin.unban_users(users)

    def refresh(self, force=False):
        """Update the countdowns while the list is on screen."""

        plugin = self.plugin

        if plugin.database is None or (not force and not self.list_box.get_mapped()):
            return

        all_records = plugin.database.get_active()
        records = self.get_filtered_records(all_records)
        version = plugin.requests_version

        self.heading.set_markup(
            "<big><b>%d</b></big> banned now    <big><b>%d</b></big> caught in total" % (
                len(all_records), plugin.database.count_users("caught", "leecher")
                + plugin.database.count_users("caught", "slow")))
        summary_text = plugin.format_statistics()

        for ban_filter, label, unban_label in plugin.BAN_FILTERS:
            self.radios[ban_filter].set_label(
                "%s (%d)" % (label, len(plugin.filter_bans(all_records, ban_filter))))

            if ban_filter == self.ban_filter:
                self.unban_all.set_label(unban_label)

        if not plugin.settings["save_requests"]:
            self.requests = (None, {})

        elif self.requests is None or self.requests[0] != version:
            self.requests = (version, plugin.database.get_requests({record["user"] for record in all_records}))

        requests = self.requests[1]

        if self.sizes is None or self.sizes[0] != plugin.database.changes:
            self.sizes = (plugin.database.changes,
                          plugin.database.get_share_sizes({record["user"] for record in all_records}))

        sizes = self.sizes[1]
        search = self.get_search_text()

        if search:
            records = [record for record in records
                       if self.matches(search, (record["user"], record["reason"], record["note"],
                                                *requests.get(record["user"], ())))]

        if search or self.ban_number or self.reason != "all":
            self.unban_all.set_label("Unban All Shown…")

        records = self.sort_records(records)
        self.unban_all.set_sensitive(bool(records))

        if len(records) > plugin.MAX_LISTED_BANS:
            summary_text += " Showing the first %d." % plugin.MAX_LISTED_BANS
            records = records[:plugin.MAX_LISTED_BANS]

        self.summary.set_label(summary_text)
        keys = [(record["user"], record["category"], record["reason"], record["offences"],
                 tuple(requests.get(record["user"], ())), record["banned_at"],
                 plugin.format_share_info(sizes[record["user"]]) if record["user"] in sizes else None,
                 record["note"])
                for record in records]

        if keys != self.keys:
            self.update_rows(keys)

        for record, key in zip(records, keys):
            status = self.rows[key][1]
            status.set_label(plugin.format_ban_status(record))
            self.colour_status(status)

    def create_row(self, key):
        plugin = self.plugin
        user, _category, reason, offences, paths, banned_at, shared_size, note = key

        if shared_size is not None:
            # Also for bans from before the size was known, once you browse them
            reason = "%s · %s" % (reason, shared_size)

        if offences > 1:
            reason = "%s ban · %s" % (plugin.ordinal(offences), reason)

        if banned_at:
            reason = "%s · caught %s" % (reason, plugin.format_time(banned_at))

        tooltip = None

        if paths:
            tooltip = "Files %s wanted, most recent first:\n%s" % (user, "\n".join(paths))

        return self.build_row(user, (reason, self.wanted_line(paths)), tooltip, note=note)


class HistoryView(UserList):
    """Everyone in the database: why they were caught, how often, which files they wanted
    and when they were unbanned."""

    MAX_LISTED = 500
    EVENT_NAMES = {"caught": "Caught", "unbanned": "Unbanned", "reformed": "Started sharing",
                   "changed": "Ban changed", "note": "Note"}

    def __init__(self, plugin, parent, application):
        from gi.repository import Gtk

        super().__init__(plugin, parent, application)

        self.loaded = None      # (database changes, search text, files shown, filters) the rows are from
        # Remembered between restarts
        self.status_filter = self.saved_choice(
            "history_filter", [item[0] for item in plugin.HISTORY_FILTERS], "all")
        # 0: any, otherwise caught once, twice… (the last choice includes more)
        self.ban_number = self.saved_choice(
            "history_ban_number", [item[0] for item in plugin.BAN_NUMBERS], 0)
        self.reason = self.saved_choice(
            "history_reason", [item[0] for item in plugin.REASON_FILTERS], "all")
        self.sort_order = self.saved_choice(
            "history_sort", [item[0] for item in plugin.HISTORY_SORT_ORDERS], "recent")
        self.search_entry.set_placeholder_text("Search names, reasons or files…")

        filter_box = Gtk.Box(spacing=18, visible=True)
        radio_class = Gtk.CheckButton if Gtk.get_major_version() >= 4 else Gtk.RadioButton
        self.radios = {}

        for status_filter, label in plugin.HISTORY_FILTERS:
            radio = radio_class(group=next(iter(self.radios.values()), None), label=label, visible=True)
            radio.set_active(status_filter == self.status_filter)
            radio.connect("toggled", self.on_status_filter, status_filter)
            self.radios[status_filter] = radio
            add(filter_box, radio)

        combo_box = Gtk.Box(spacing=12, visible=True)
        self.create_combo(
            combo_box, "Ban:", [(str(number), label) for number, label in plugin.BAN_NUMBERS],
            str(self.ban_number), self.on_ban_number)
        self.create_combo(combo_box, "Reason:", plugin.REASON_FILTERS, self.reason, self.on_reason)
        self.create_combo(combo_box, "Sort by:", plugin.HISTORY_SORT_ORDERS, self.sort_order, self.on_sort_order)

        self.scrolled_window.get_style_context().add_class("border-bottom")
        buttons = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, visible=True)
        add(buttons, Gtk.Box(hexpand=True, visible=True))
        add(buttons, self.create_ban_button())

        frame_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(frame_box, self.scrolled_window)
        add(frame_box, buttons)

        for widget in (self.heading, self.summary, self.search_entry, filter_box, combo_box,
                       Gtk.Frame(child=frame_box, visible=True)):
            add(self.widget, widget)

        self.refresh(force=True)

    def on_status_filter(self, button, status_filter):
        # Also called for the button that was turned off
        if button.get_active():
            self.status_filter = status_filter
            self.save_choice("history_filter", status_filter)
            self.refresh(force=True)

    def on_ban_number(self, combo):
        self.ban_number = int(combo.get_active_id() or 0)
        self.save_choice("history_ban_number", self.ban_number)
        self.refresh(force=True)

    def on_reason(self, combo):
        self.reason = combo.get_active_id() or "all"
        self.save_choice("history_reason", self.reason)
        self.refresh(force=True)

    def on_sort_order(self, combo):
        self.sort_order = combo.get_active_id() or "recent"
        self.save_choice("history_sort", self.sort_order)
        self.refresh(force=True)

    def get_status(self, record):
        """timed or permanent while banned now, otherwise unbanned."""

        if record["active"] and self.plugin.is_punished(record["user"]):
            return "permanent" if record["expires_at"] is None else "timed"

        return "unbanned"

    def sharing_since(self, record, status):
        """When a user who isn't banned now was last found sharing enough, if that was
        after their last ban: a "Started sharing" event, or their latest check. None if
        they're banned, haven't been checked since, or the latest check found otherwise."""

        if status != "unbanned":
            return None

        last_caught = record["last_caught"] or 0
        reformed_at = record["reformed_at"] or 0
        seen_at = record["seen_at"] or 0

        if seen_at and seen_at >= reformed_at:
            # The latest check is newer: it decides
            return seen_at if record["seen_outcome"] == "sharer" and seen_at > last_caught else None

        return reformed_at if reformed_at > last_caught else None

    def matches_ban_number(self, record):
        if not self.ban_number:
            return True

        # Offences go back to 0 when a ban ends, so count how often they were caught
        times = max(record["times"], 1)
        last = self.plugin.BAN_NUMBERS[-1][0]
        return times >= last if self.ban_number == last else times == self.ban_number

    def sort_records(self, records, statuses):
        """Sorts are stable, so ties stay in order of latest activity."""

        order = self.sort_order
        never = float("inf")

        def status(record):
            return statuses[record["user"], record["category"]]

        def unbanned_at(record):
            return record["unbanned_at"] or record["ended_at"]

        if order == "unban":
            # Banned users first, soonest unban first, permanent bans after the timers
            key = lambda record: (status(record) == "unbanned", record["expires_at"] or never)
        elif order == "most_left":
            key = lambda record: (status(record) == "unbanned", -(record["expires_at"] or never))
        elif order == "newest":
            key = lambda record: (not record["last_caught"], -(record["last_caught"] or 0))
        elif order == "oldest":
            key = lambda record: (not record["last_caught"], record["last_caught"] or 0)
        elif order == "unbanned":
            # Users who are banned now last
            key = lambda record: (status(record) != "unbanned" or not unbanned_at(record),
                                  -(unbanned_at(record) or 0))
        elif order == "most_bans":
            key = lambda record: -record["times"]
        elif order == "name":
            key = lambda record: record["user"].casefold()
        else:
            # Latest activity, as the database returns them
            return records

        return sorted(records, key=key)

    def refresh(self, force=False):
        plugin = self.plugin
        database = plugin.database

        if database is None or (not force and not self.list_box.get_mapped()):
            return

        search = self.get_search_text()
        show_files = plugin.settings["save_requests"]
        state = (database.changes, search, show_files, self.status_filter, self.ban_number, self.reason,
                 self.sort_order)

        if state == self.loaded:
            return

        self.loaded = state
        records = database.get_history()
        requests = database.get_requests({record["user"] for record in records}) if show_files else {}
        users = {record["user"] for record in records}
        sizes = database.get_share_sizes(users)

        self.heading.set_markup("<big><b>%d</b></big> users in history" % len(users))

        statuses = {(record["user"], record["category"]): self.get_status(record) for record in records}
        sharing = {}

        for record in records:
            key = (record["user"], record["category"])
            since = self.sharing_since(record, statuses[key])

            if since:
                sharing[key] = since

        downloads = {(record["user"], record["category"]) for record in records
                     if (record["reason"] or "").startswith(plugin.DOWNLOADS_REASONS)}

        for status_filter, label in plugin.HISTORY_FILTERS:
            if status_filter == "sharing":
                count = len(sharing)
            elif status_filter == "downloads":
                count = len(downloads)
            else:
                count = sum(1 for status in statuses.values() if status_filter in ("all", status))

            self.radios[status_filter].set_label("%s (%d)" % (label, count))

        if self.status_filter == "sharing":
            records = [record for record in records if (record["user"], record["category"]) in sharing]
        elif self.status_filter == "downloads":
            records = [record for record in records if (record["user"], record["category"]) in downloads]
        elif self.status_filter != "all":
            records = [record for record in records
                       if statuses[record["user"], record["category"]] == self.status_filter]

        records = [record for record in records if self.matches_ban_number(record)]

        if self.reason != "all":
            records = [record for record in records if plugin.reason_kind(record) == self.reason]

        if search:
            records = [record for record in records
                       if self.matches(search, (record["user"], record["reason"], record["unban_reason"],
                                                record["note"], *requests.get(record["user"], ())))]

        days = plugin.settings["forget_days"]
        summary = ("Users are forgotten %d days after their last ban ended." % days if days
                   else "Users are never forgotten.")

        records = self.sort_records(records, statuses)

        if len(records) > self.MAX_LISTED:
            summary += " Showing the first %d." % self.MAX_LISTED
            records = records[:self.MAX_LISTED]

        self.summary.set_label(summary)
        keys = [(record["user"], record["category"], record["reason"], record["offences"],
                 bool(record["active"]), record["expires_at"], record["times"], record["last_caught"],
                 record["unbanned_at"], record["unban_reason"], record["ended_at"],
                 tuple(requests.get(record["user"], ())),
                 plugin.format_share_info(sizes[record["user"]]) if record["user"] in sizes else None,
                 record["note"], sharing.get((record["user"], record["category"])))
                for record in records]

        if keys != self.keys:
            self.update_rows(keys)

    def create_row(self, key):
        plugin = self.plugin
        (user, category, reason, _offences, active, expires_at, times, last_caught, unbanned_at,
         unban_reason, ended_at, paths, shared_size, note, sharing_since) = key

        if shared_size is not None:
            reason = "%s · %s" % (reason, shared_size)

        kind = "Slow user" if category == "slow" else "Leecher"
        caught = "%s · caught %s" % (kind, "once" if times <= 1 else "%d times" % times)

        if last_caught:
            caught += ", last %s" % plugin.format_time(last_caught)

        if active and plugin.is_punished(user):
            status = "Banned now" if expires_at is None else "Banned until %s" % plugin.format_time(expires_at)
        elif unbanned_at:
            status = "Unbanned %s · %s" % (plugin.format_time(unbanned_at), unban_reason)
        elif ended_at:
            status = "Unbanned %s" % plugin.format_time(ended_at)
        else:
            status = "Not banned"

        if sharing_since:
            status += " · Sharing now (checked %s)" % plugin.format_time(sharing_since)

        lines = ["%s · %s" % (caught, reason), status, self.wanted_line(paths)]

        timeline = []

        for event in plugin.database.get_events(user):
            name = self.EVENT_NAMES.get(event["event"], event["event"])
            details = ": " + event["reason"] if event["reason"] else ""
            timeline.append("%s  %s%s" % (plugin.format_time(event["time"]), name, details))

        tooltip = "\n".join(timeline)

        if paths:
            tooltip += "\n\nFiles wanted, most recent first:\n" + "\n".join(paths)

        row, right = self.build_row(user, lines, tooltip.strip() or None, note=note)
        # The status is the second line here: it colours the name, and itself
        style = status_style(status)
        restyle(right.al_name, "al-name-", style)

        for label in right.al_lines:
            if label.get_label() == status:
                label.get_style_context().remove_class("dim-label")
                restyle(label, "al-", style)

        return row, right


class IpBlocksView(UserList):
    """Nicotine+'s IP block list, with Anti-Leecher's ban for each (why, until when), and the
    ones whose ban has ended but stay blocked."""

    FILTERS = (("all", "All"), ("active", "Banned by Anti-Leecher"), ("ended", "Ban ended (⚠️)"),
               ("yours", "Blocked by you"))

    def __init__(self, plugin, parent, application):
        from gi.repository import Gtk

        super().__init__(plugin, parent, application)
        self.kind = self.saved_choice("ip_filter", [item[0] for item in self.FILTERS], "all")
        self.search_entry.set_placeholder_text("Search IPs or names…")
        self.scrolled_window.get_style_context().add_class("border-bottom")

        buttons = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, visible=True)
        self.unblock_selected = Gtk.Button(label="Unblock Selected IPs", sensitive=False, visible=True,
                                           tooltip_text="Lift the IP block (the user's ban, if any, stays)")
        self.unblock_selected.connect("clicked", self.on_unblock_selected)
        self.unblock_selected.get_style_context().add_class("flat")
        add(buttons, self.unblock_selected)
        self.list_box.connect(
            "selected-rows-changed",
            lambda box: self.unblock_selected.set_sensitive(bool(box.get_selected_rows())))

        combo_box = Gtk.Box(spacing=12, visible=True)
        self.create_combo(combo_box, "Show:", self.FILTERS, self.kind, self.on_kind)

        frame_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=True)
        add(frame_box, self.scrolled_window)
        add(frame_box, buttons)

        for widget in (self.heading, self.summary, self.search_entry, combo_box,
                       Gtk.Frame(child=frame_box, visible=True)):
            add(self.widget, widget)

        self.refresh(force=True)

    def on_kind(self, combo):
        self.kind = combo.get_active_id() or "all"
        self.save_choice("ip_filter", self.kind)
        self.refresh(force=True)

    def refresh(self, force=False):
        plugin = self.plugin

        if plugin.database is None or (not force and not self.list_box.get_mapped()):
            return

        every = plugin.ip_block_rows()
        rows = plugin.ip_block_rows(self.get_search_text())

        if self.kind != "all":
            rows = [row for row in rows if row["kind"] == self.kind]

        self.heading.set_markup("<big><b>%d</b></big> IPs blocked    <big><b>%d</b></big> ban ended, still "
                                "blocked" % (len(every), sum(1 for row in every if row["kind"] == "ended")))
        self.summary.set_label(plugin.ip_blocks_summary(every) + " IPs change hands: an old block can stop "
                               "someone else. Also in Preferences → Ban List.")
        keys = [(row["user"] or row["ip"], row["ip"], row["status"]) for row in rows]

        if keys != self.keys:
            self.update_rows(keys)

    COLOUR_REASON = False       # the line under a name is the IP

    def create_row(self, key):
        user, ip, status = key
        return self.build_row(user, (ip,), status_text=status)

    def on_delete_key(self):
        count = len(self.list_box.get_selected_rows())

        if count:
            self.ask_then("Unblock", "Unblock %d IP address%s?" % (count, "" if count == 1 else "es"),
                          self.on_unblock_selected)

    def on_unblock_selected(self, *_args):
        ips = [self.keys[row.get_index()][1] for row in self.list_box.get_selected_rows()]

        for ip in ips:
            # Nicotine+'s own way (as Preferences → Ban List): saved, and its lists updated
            self.plugin.core.network_filter.unban_user_ip(ip_address=ip)

        self.plugin.log("Unblocked %d IP address%s: %s", (len(ips), "" if len(ips) == 1 else "es", ", ".join(ips)))
        self.refresh(force=True)


class TradersView:
    """The Trader List: people who trade files but don't share them, each added by hand with a
    note, banned with the reason Trader while they're here. Exported on its own."""

    def __init__(self, plugin, parent):
        from gi.repository import Gtk, Pango

        self.plugin = plugin
        self.parent = parent
        self.shown = None
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=True)
        self.heading = Gtk.Label(xalign=0, wrap=True, visible=True)
        summary = Gtk.Label(label="People who trade files but don't share them. Everyone here is banned with "
                                  "the reason Trader; Remove unbans them.", xalign=0, wrap=True, visible=True)
        summary.get_style_context().add_class("dim-label")

        adding = Gtk.Box(spacing=6, visible=True)
        self.user_entry = Gtk.Entry(placeholder_text="Username", width_chars=20, visible=True)
        self.note_entry = Gtk.Entry(placeholder_text="Note, e.g. offered trades in chat, shares nothing",
                                    hexpand=True, visible=True)
        add_button = Gtk.Button(label="➕ Add Trader", visible=True)
        add_button.get_style_context().add_class("suggested-action")

        for widget in (self.user_entry, self.note_entry):
            widget.connect("activate", self.on_add)

        add_button.connect("clicked", self.on_add)
        export_button = Gtk.Button(label="Export Traders…", visible=True,
                                   tooltip_text="Only the traders, with their notes, to a CSV file")
        export_button.connect("clicked", lambda *_args: plugin.on_export_bans(parent, "traders"))

        for widget in (self.user_entry, self.note_entry, add_button, export_button):
            add(adding, widget)

        self.list_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, visible=True)
        scrolled = Gtk.ScrolledWindow(child=self.list_box, hexpand=True, vexpand=True, min_content_height=125,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER, visible=True)
        self.pango = Pango

        for widget in (self.heading, summary, adding, scrolled):
            add(self.widget, widget)

    NOTE_SAVE_DELAY = 800       # milliseconds after the last key: a note is saved once you pause

    def note_typed(self, user, entry):
        from gi.repository import GLib

        timers = self.__dict__.setdefault("note_timers", {})

        if user in timers:
            GLib.source_remove(timers.pop(user))

        def save():
            timers.pop(user, None)
            self.plugin.set_trader_note(user, entry.get_text())
            return False

        timers[user] = GLib.timeout_add(self.NOTE_SAVE_DELAY, save)

    def on_add(self, *_args):
        user = self.user_entry.get_text().strip()

        if not user:
            self.user_entry.grab_focus()
            return

        self.plugin.add_trader(user, self.note_entry.get_text().strip())
        self.user_entry.set_text("")
        self.note_entry.set_text("")
        self.refresh(force=True)
        self.user_entry.grab_focus()

    def refresh(self, force=False):
        from gi.repository import Gtk

        plugin = self.plugin

        if plugin.database is None or (not force and not self.widget.get_mapped()):
            return

        traders = plugin.trader_rows()
        self.heading.set_markup("<big><b>%d</b></big> trader%s" % (len(traders), "" if len(traders) == 1 else "s"))

        # Only who's on the list redraws it: a note being typed in stays put (its box is the one
        # you're typing in)
        users = [trader["user"] for trader in traders]

        if users == self.shown:
            return

        self.shown = users

        for row in list(self.list_box):
            if isinstance(row, Gtk.ListBoxRow):
                self.list_box.remove(row)

        for trader in traders:
            line = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10, visible=True)
            name = Gtk.Label(label=trader["user"], xalign=0, width_chars=20, visible=True)
            restyle(name, "al-why-", "trader")
            note = Gtk.Entry(text=trader["note"], placeholder_text="Note", hexpand=True, visible=True)
            note.connect("changed", lambda entry, user=trader["user"]: self.note_typed(user, entry))
            remove = Gtk.Button(label="Remove", visible=True, tooltip_text="Take them off the list and unban them")
            remove.get_style_context().add_class("flat")
            remove.connect("clicked", lambda _button, user=trader["user"]: (plugin.remove_trader(user),
                                                                             self.refresh(force=True)))

            for widget in (name, note, remove):
                add(line, widget)

            row = Gtk.ListBoxRow(child=line, visible=True)
            add(self.list_box, row)


class StatsView:
    """What happened to everyone who requested files: one bar split by result, the figures
    beside it, and the share counts suspicious users had."""

    RANGES = (("today", "Today"), ("week", "7 days"), ("month", "30 days"), ("all", "All time"))

    # Results in a fixed order, each with its own color for light and dark themes
    # (categorical palette, checked for color blindness and contrast)
    OUTCOMES = (
        ("sharer", "Sharers", "#257de0", "#338ced"),
        ("leecher", "Leechers", "#f47230", "#e76624"),
        ("private", "Mostly private", "#00b894", "#00a888"),
        ("spoofed", "Spoofed", "#f2a600", "#d28e05"),
        ("suspicious", "Suspicious shares", "#ee7fac", "#e24d8b"),
        ("bot", "Bots", "#008a17", "#0aac23"),
    )
    # Share counts are listed for every result but sharers
    PATTERN_OUTCOMES = ("leecher", "private", "spoofed", "suspicious", "bot")
    # Show only share counts that at least this many users had (1 = all)
    TIMES = ((1, "All"),) + tuple((number, "Seen %d+ times" % number) for number in range(2, 11))
    DEFAULT_TIMES = 2
    PATTERN_ROWS = 10           # rows for each result with All
    FILTERED_PATTERN_ROWS = 25  # and when only some are shown
    BAR_HEIGHT = 28
    GAP = 2         # between segments, in the background color
    RADIUS = 4      # rounded outer ends

    def __init__(self, plugin, parent):
        from gi.repository import Gtk

        self.plugin = plugin
        self.parent = parent
        self.loaded = None
        self.counts = []        # [(outcome, label, light color, dark color, users)]
        self.spans = []         # [(start x, end x, label, users)] of the drawn segments
        self.range = plugin.settings.get("stats_range", "week")

        if self.range not in dict(self.RANGES):
            self.range = "week"

        try:
            self.times = int(plugin.settings.get("stats_min_times", self.DEFAULT_TIMES))
        except (TypeError, ValueError):
            self.times = self.DEFAULT_TIMES

        if self.times not in dict(self.TIMES):
            self.times = self.DEFAULT_TIMES

        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=True)
        self.heading = Gtk.Label(xalign=0, wrap=True, visible=True)
        self.summary = Gtk.Label(xalign=0, wrap=True, visible=True)
        self.summary.get_style_context().add_class("dim-label")

        range_box = Gtk.Box(spacing=18, visible=True)
        radio_class = Gtk.CheckButton if Gtk.get_major_version() >= 4 else Gtk.RadioButton
        group = None

        for range_id, label in self.RANGES:
            radio = radio_class(group=group, label=label, visible=True)
            radio.set_active(range_id == self.range)
            radio.connect("toggled", self.on_range, range_id)
            group = group or radio
            add(range_box, radio)

        if Gtk.get_major_version() >= 4:
            self.bar = snapshot_area(lambda width, _height: self.bar_segments(width))
        else:
            self.bar = Gtk.DrawingArea()
            self.bar.connect("draw", lambda area, cr: self.draw_bar(
                cr, area.get_allocated_width(), area.get_allocated_height()))

        self.bar.set_hexpand(True)
        self.bar.set_has_tooltip(True)
        self.bar.set_visible(True)
        self.bar.set_size_request(-1, self.BAR_HEIGHT)
        self.bar.connect("query-tooltip", self.on_query_tooltip)

        # The figures for each part, which also tell the parts apart without color
        self.legend = Gtk.Grid(column_spacing=18, row_spacing=6, visible=True)
        self.legend_labels = {}

        for row, (outcome, label, light, dark) in enumerate(self.OUTCOMES):
            colors = (light, dark)

            if Gtk.get_major_version() >= 4:
                swatch = snapshot_area(lambda width, _height, colors=colors:
                                       [(0, width, self.color(colors), 2, 2)])
            else:
                swatch = Gtk.DrawingArea()
                swatch.connect("draw", lambda area, cr, colors=colors: self.draw_swatch(
                    area, cr, area.get_allocated_width(), area.get_allocated_height(), colors))

            name = Gtk.Label(label=label, xalign=0, visible=True)
            users = Gtk.Label(xalign=1, visible=True)
            share = Gtk.Label(xalign=1, visible=True)
            share.get_style_context().add_class("dim-label")
            self.legend_labels[outcome] = (users, share)

            swatch.set_valign(Gtk.Align.CENTER)
            swatch.set_visible(True)
            swatch.set_size_request(12, 12)

            for column, widget in enumerate((swatch, name, users, share)):
                self.legend.attach(widget, column, row, 1, 1)

        patterns_heading = Gtk.Label(label="Share counts of everyone but sharers", xalign=0,
                                     margin_top=12, visible=True)
        patterns_heading.get_style_context().add_class("heading")

        # Show only the share counts that this many users had
        times_box = Gtk.Box(spacing=6, visible=True)
        self.times_combo = Gtk.ComboBoxText(visible=True)

        for number, label in self.TIMES:
            self.times_combo.append(str(number), label)

        self.times_combo.set_active_id(str(self.times))
        self.times_combo.connect("changed", self.on_times)
        add(times_box, Gtk.Label(label="Show:", visible=True))
        add(times_box, self.times_combo)

        self.patterns = Gtk.Label(xalign=0, wrap=True, selectable=True, visible=True)

        reset_button = Gtk.Button(label="Reset Statistics…", halign=Gtk.Align.START, margin_top=12, visible=True)
        reset_button.connect("clicked", self.on_reset)

        for widget in (self.heading, self.summary, range_box, self.bar, self.legend, patterns_heading,
                       times_box, self.patterns, reset_button):
            add(self.widget, widget)

        self.refresh(force=True)

    # Colors #

    def is_dark(self):
        """True if the theme has light text on a dark background."""

        try:
            color = self.bar.get_color()                                     # GTK 4.10+
        except AttributeError:
            color = self.bar.get_style_context().get_color(self.bar.get_state_flags())

        return (0.2126 * color.red + 0.7152 * color.green + 0.0722 * color.blue) > 0.5

    @staticmethod
    def hex_to_rgb(value):
        return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))

    def color(self, colors):
        """The (light, dark) color for the theme."""
        return colors[1] if self.is_dark() else colors[0]

    def draw_swatch(self, _area, cr, width, height, colors):
        cr.set_source_rgb(*self.hex_to_rgb(self.color(colors)))
        self.rounded_rectangle(cr, 0, 0, width, height, 2, True, True)
        cr.fill()

    @staticmethod
    def rounded_rectangle(cr, x, y, width, height, radius, round_start, round_end):
        import math

        radius = min(radius, width / 2, height / 2)
        start = radius if round_start else 0
        end = radius if round_end else 0

        cr.new_sub_path()
        cr.move_to(x + start, y)
        cr.line_to(x + width - end, y)

        if end:
            cr.arc(x + width - end, y + end, end, -math.pi / 2, 0)
            cr.line_to(x + width, y + height - end)
            cr.arc(x + width - end, y + height - end, end, 0, math.pi / 2)
        else:
            cr.line_to(x + width, y)
            cr.line_to(x + width, y + height)

        cr.line_to(x + start, y + height)

        if start:
            cr.arc(x + start, y + height - start, start, math.pi / 2, math.pi)
            cr.line_to(x, y + start)
            cr.arc(x + start, y + start, start, math.pi, 3 * math.pi / 2)
        else:
            cr.line_to(x, y)

        cr.close_path()

    def bar_segments(self, width):
        """The bar's parts as [(x, width, color, radius at the start, radius at the end)],
        a gap between them; also remembered in self.spans for the tooltips."""

        self.spans = []
        segments = []
        parts = [part for part in self.counts if part[4]]
        total = sum(part[4] for part in parts)

        if not total:
            return segments

        dark = self.is_dark()
        available = width - self.GAP * (len(parts) - 1)
        x = 0.0

        for index, (_outcome, label, light, dark_color, users) in enumerate(parts):
            part_width = max(available * users / total, 1.0)
            segments.append((x, part_width, dark_color if dark else light,
                             self.RADIUS if index == 0 else 0, self.RADIUS if index == len(parts) - 1 else 0))
            self.spans.append((x, x + part_width + self.GAP, label, users))
            x += part_width + self.GAP

        return segments

    def draw_bar(self, cr, width, height):
        """GTK 3"""
        for x, part_width, color, start, end in self.bar_segments(width):
            cr.set_source_rgb(*self.hex_to_rgb(color))
            self.rounded_rectangle(cr, x, 0, part_width, height, self.RADIUS, bool(start), bool(end))
            cr.fill()

    def on_query_tooltip(self, _widget, pos_x, _pos_y, _keyboard_mode, tooltip):
        total = sum(part[4] for part in self.counts)

        for start, end, label, users in self.spans:
            if start <= pos_x < end:
                tooltip.set_text("%s: %d user%s (%s)" % (label, users, "" if users == 1 else "s",
                                                         self.format_percent(users, total)))
                return True

        return False

    @staticmethod
    def format_percent(part, total):
        if not total:
            return "0%"

        percent = 100.0 * part / total
        return "%.1f%%" % percent if 0 < percent < 10 else "%d%%" % round(percent)

    # Data #

    def get_since(self):
        now = time.time()

        if self.range == "today":
            local = time.localtime(now)
            return time.mktime((local.tm_year, local.tm_mon, local.tm_mday, 0, 0, 0, 0, 0, -1))

        return {"week": now - 7 * 86400, "month": now - 30 * 86400}.get(self.range, 0)

    def on_range(self, button, range_id):
        if button.get_active():
            self.range = range_id
            self.plugin.settings["stats_range"] = range_id
            self.refresh(force=True)

    def on_times(self, combo):
        try:
            self.times = int(combo.get_active_id() or 1)
        except ValueError:
            self.times = 1

        self.plugin.settings["stats_min_times"] = self.times
        self.refresh(force=True)

    def on_reset(self, _button):
        from pynicotine.gtkgui.widgets.dialogs import OptionDialog

        OptionDialog(
            **dialog_owner(OptionDialog, self.parent),
            title="Reset Statistics",
            message="Forget the results of every user checked so far? Bans and history are kept.",
            destructive_response_id="ok",
            callback=self.on_reset_response
        ).present()

    def on_reset_response(self, *_args):
        if self.plugin.database is not None:
            self.plugin.database.clear_outcomes()
            self.refresh(force=True)

    def refresh(self, force=False):
        plugin = self.plugin
        database = plugin.database

        if database is None or (not force and not self.widget.get_mapped()):
            return

        state = (database.changes, self.range, self.times, plugin.settings["record_stats"])

        if state == self.loaded and not force:
            return

        self.loaded = state
        since = self.get_since()
        found = database.get_outcome_counts(since)
        self.counts = [(outcome, label, light, dark, found.get(outcome, 0))
                       for outcome, label, light, dark in self.OUTCOMES]
        total = sum(part[4] for part in self.counts)

        self.heading.set_markup("<big><b>%d</b></big> user%s checked" % (total, "" if total == 1 else "s"))

        if not plugin.settings["record_stats"]:
            self.summary.set_label("Statistics are turned off (Other page, shown with Advanced).")
        elif not total:
            self.summary.set_label("Nobody has been checked in this time yet.")
        else:
            self.summary.set_label("Each user counts once, with the result of their latest check.")

        for outcome, _label, _light, _dark, users in self.counts:
            users_label, share_label = self.legend_labels[outcome]
            users_label.set_label(str(users))
            share_label.set_label(self.format_percent(users, total))

        self.patterns.set_markup(self.share_counts_markup(since))
        self.line_up_patterns()

        self.bar.queue_draw()

    def line_up_patterns(self):
        """Tab stops for the share counts' columns, wide enough for their longest words."""

        if getattr(self, "pattern_tabs", False):
            return

        try:
            from gi.repository import Pango

            layout = self.patterns.create_pango_layout("00000 folders")
            width = layout.get_pixel_size()[0] + 24
            tabs = Pango.TabArray.new(2, True)
            tabs.set_tab(0, Pango.TabAlign.LEFT, width)
            tabs.set_tab(1, Pango.TabAlign.LEFT, width * 2)
            self.patterns.set_tabs(tabs)
            self.pattern_tabs = True
        except Exception:
            pass        # GTK too old for tab stops: a tab still parts them

    def share_counts_markup(self, since):
        """The most common share counts for each result but sharers, most common first,
        only those that at least self.times users had."""

        from html import escape

        groups = []
        labels = {outcome: label for outcome, label, _light, _dark in self.OUTCOMES}
        try:
            dark_theme = self.is_dark()
        except Exception:
            dark_theme = False      # not on screen yet
        colours = {outcome: dark if dark_theme else light for outcome, _label, light, dark in self.OUTCOMES}
        times = getattr(self, "times", 1)
        filtered = times > 1
        limit = self.FILTERED_PATTERN_ROWS if filtered else self.PATTERN_ROWS

        for outcome in self.PATTERN_OUTCOMES:
            rows = self.plugin.database.get_share_patterns(since, (outcome,), limit=limit, times=times)

            if not rows:
                continue

            # Lined up in columns (the label's tab stops): files, folders, users
            lines = ["%d files\t%d folders\t%d user%s" % (row["files"], row["folders"], row["users"],
                                                          "" if row["users"] == 1 else "s") for row in rows]

            if filtered:
                more = self.plugin.database.count_share_patterns(since, (outcome,), times) - len(rows)

                if more > 0:
                    lines.append("<i>…and %d more</i>" % more)

            groups.append('<span foreground="%s"><b>%s</b></span>\n%s' % (
                colours[outcome], escape(labels[outcome]), "\n".join(lines)))

        if groups:
            return "\n\n".join(groups)

        if filtered:
            return "None %s." % escape(dict(self.TIMES)[times].lower())

        return "None yet."


class FreeFolderPicker:
    """The folders you share as a tree, with a tick box on each. Subfolders are read from
    disk when a folder is opened. Ticking changes the Free folders entries kept here."""

    FREE, PARTLY, NAME, VIRTUAL, REAL = range(5)

    def __init__(self, plugin, shares, entries):
        from gi.repository import Gtk

        self.plugin = plugin
        self.entries = [entry.strip() for entry in entries if entry.strip()]
        self.store = Gtk.TreeStore(bool, bool, str, str, str)
        self.view = Gtk.TreeView(model=self.store, headers_visible=False, visible=True)

        toggle = Gtk.CellRendererToggle()
        toggle.connect("toggled", self.on_toggled)
        text = Gtk.CellRendererText()
        column = Gtk.TreeViewColumn()
        column.pack_start(toggle, False)
        column.add_attribute(toggle, "active", self.FREE)
        column.add_attribute(toggle, "inconsistent", self.PARTLY)
        column.pack_start(text, True)
        column.add_attribute(text, "text", self.NAME)
        self.view.append_column(column)
        self.view.connect("test-expand-row", self.on_expand)

        self.widget = Gtk.ScrolledWindow(child=self.view, min_content_height=320, min_content_width=440,
                                         hexpand=True, vexpand=True, visible=True)

        for name, path in shares:
            self.add_folder(None, "%s  (%s)" % (name, path), name, path)

        self.refresh()

    def add_folder(self, parent_iter, label, virtual_path, real_path):
        iterator = self.store.append(parent_iter, [False, False, label, virtual_path, real_path])
        # Empty row, so the folder gets an arrow. Its subfolders are read when it's opened.
        self.store.append(iterator, [False, False, "", "", ""])

    @staticmethod
    def list_subfolders(path):
        try:
            with os.scandir(path) as entries:
                names = [entry.name for entry in entries
                         if not entry.name.startswith(".") and entry.is_dir()]
        except OSError:
            return []

        return sorted(names, key=str.casefold)

    def on_expand(self, _view, iterator, _path):
        store = self.store
        child = store.iter_children(iterator)

        if child is None or store.get_value(child, self.VIRTUAL):
            return False    # read already

        virtual_path = store.get_value(iterator, self.VIRTUAL)
        real_path = store.get_value(iterator, self.REAL)
        names = self.list_subfolders(real_path)

        for name in names:
            self.add_folder(iterator, name, virtual_path + "/" + name, os.path.join(real_path, name))

        store.remove(child)
        self.refresh()
        return not names    # nothing inside, so don't open it

    def on_toggled(self, _renderer, path):
        iterator = self.store.get_iter_from_string(str(path))
        self.entries = self.plugin.set_folder_free(
            self.entries, self.store.get_value(iterator, self.VIRTUAL),
            self.store.get_value(iterator, self.REAL), not self.store.get_value(iterator, self.FREE))
        self.refresh()

    def refresh(self, iterator=None):
        plugin = self.plugin
        iterator = self.store.get_iter_first() if iterator is None else iterator

        while iterator is not None:
            virtual_path = self.store.get_value(iterator, self.VIRTUAL)

            if virtual_path:
                real_path = self.store.get_value(iterator, self.REAL)
                partly = any(plugin.entry_inside(entry, virtual_path, real_path) for entry in self.entries)
                self.store.set_value(iterator, self.FREE, plugin.is_free_file(virtual_path, real_path,
                                                                              self.entries))
                self.store.set_value(iterator, self.PARTLY, partly)

                child = self.store.iter_children(iterator)

                if child is not None:
                    self.refresh(child)

            iterator = self.store.iter_next(iterator)


class SettingsForm:
    """Settings being edited, in the settings dialog or in the main window tab. The plugin keeps
    running meanwhile, so the lists it changes by itself are kept up to date."""

    LIVE_LISTS = ("detected_leechers", "never_ban", "permanent_bans")

    def __init__(self, plugin, dialog):
        self.plugin = plugin
        self.dialog = dialog
        self.layout = None
        self.stack = None
        self.view = None        # detected users
        self.history = None
        self.stats = None
        self.ip_blocks = None
        self.settings_check = None
        self.set_baseline()

    def read(self, name):
        return self.dialog._get_widget_data(  # pylint: disable=protected-access
            self.dialog.option_widgets[name])

    def set_baseline(self):
        """Remember the current contents, to find out what the user changed."""

        self.baseline = {name: self.read(name) for name in self.dialog.option_widgets}

        for name in self.LIVE_LISTS:
            self.baseline[name] = list(self.plugin.settings[name])

    def get_changes(self):
        changes = {}

        for name, old_value in self.baseline.items():
            value = self.read(name)

            if name in self.LIVE_LISTS:
                changed = set(value) != set(old_value)
            else:
                changed = value != old_value

            if changed:
                changes[name] = value

        return changes

    def sync(self):
        """Show users who were detected or unbanned in the meantime, without losing the
        user's own edits of the lists."""

        for name in self.LIVE_LISTS:
            live = list(self.plugin.settings[name])
            old_value = self.baseline[name]

            if live == old_value:
                continue

            treeview = self.dialog.option_widgets.get(name)

            if treeview is None:
                # Not on screen (the window shows another plugin's settings now)
                continue

            shown = self.read(name)
            removed = set(old_value) - set(shown)
            added = set(shown) - set(old_value)
            target = (set(live) - removed) | added

            for iterator in list(treeview.iterators.values()):
                if treeview.get_row_value(iterator, "description") not in target:
                    treeview.remove_row(iterator)

            for item in dict.fromkeys(live):
                if item in target and item not in shown:
                    treeview.row_id += 1
                    treeview.add_row([item, treeview.row_id], select_row=False)

            self.baseline[name] = live

    def save(self):
        self.sync()

        # Leave everything else as it is, since it may have been changed elsewhere
        for name, value in self.get_changes().items():
            self.plugin.settings[name] = value

        self.set_baseline()

    def refresh(self, force=False):
        if force or (self.layout is not None and self.layout.get_mapped()):
            self.sync()

        if self.settings_check is not None and (force or (self.layout is not None and self.layout.get_mapped())):
            self.plugin.update_settings_check(self)

        for view in (self.view, self.history, self.stats, getattr(self, "ip_blocks", None),
                     getattr(self, "traders", None)):
            if view is not None:
                view.refresh(force)

        self.count_pages()

    def count_pages(self):
        """How many each list holds, on its sidebar entry: "Detected users (42)"."""

        plugin = self.plugin
        stack = getattr(self, "stack", None)

        if stack is None or plugin.database is None or not hasattr(stack, "get_page"):
            return

        try:
            ip_rows = plugin.ip_block_rows()
            state = (plugin.database.changes, len(ip_rows), len(plugin.get_trader_names()))

            if state == getattr(self, "counted", None):
                return

            self.counted = state
            counts = {plugin.LIST_PAGE: len(plugin.database.get_active()),
                      plugin.HISTORY_PAGE: len(plugin.database.get_history()),
                      plugin.IP_PAGE: len(ip_rows), plugin.TRADERS_PAGE: len(plugin.get_trader_names())}

            for title, count in counts.items():
                page = stack.get_child_by_name(title)

                if page is not None:
                    stack.get_page(page).set_title("%s (%d)" % (title, count) if count else title)
        except Exception as error:
            plugin.log("Couldn't count the lists: %s", error)


class MainTab:
    """Tab in the main window, with the detected users and the settings. Has the attributes
    Nicotine+ expects from its own tabs."""

    PAGE_ID = "anti_leecher"
    TITLE = "Anti-Leecher"

    def __init__(self, plugin, application):
        from gi.repository import Gtk

        self.plugin = plugin
        self.application = application
        self.window = application.window
        self.form = None
        self.fallback_view = None   # only the list, if the settings can't be shown
        self.dialog = None          # settings dialog that is never shown, creates the options
        self.dialog_widget = None
        self.toolbar_default_widget = None

        self.page = Gtk.Box(width_request=580, visible=True)
        self.page.id = self.PAGE_ID
        self.container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)

        # Nicotine+ moves the toolbar to the header bar, if that is enabled (no title: the tab says it)
        self.toolbar = Gtk.Box(visible=False)
        # Empty (no title): no margins, so it takes no room and the tab starts at the top
        toolbar_content = Gtk.Box(hexpand=True, spacing=6, visible=True)
        self.toolbar_start_content = Gtk.Box(hexpand=True, visible=True)
        self.toolbar_end_content = Gtk.Box(valign=Gtk.Align.CENTER, visible=True)

        # Filled when the tab is opened for the first time, to not slow down startup
        self.content = Gtk.Box(vexpand=True, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12,
                               visible=True)

        # Buttons for the settings
        self.action_bar = Gtk.Box(spacing=6, margin_bottom=12, margin_start=12, margin_end=12, visible=False)
        self.status_label = Gtk.Label(xalign=1, hexpand=True, margin_end=6, visible=True)
        self.status_label.get_style_context().add_class("dim-label")
        undo_button = Gtk.Button(label="Undo", visible=True)
        undo_button.connect("clicked", self.on_undo)
        self.apply_button = Gtk.Button(label="Apply", visible=True)
        self.apply_button.connect("clicked", self.on_apply)
        self.apply_button.get_style_context().add_class("suggested-action")

        for box, widget in (
            (toolbar_content, self.toolbar_start_content), (toolbar_content, self.toolbar_end_content),
            (self.action_bar, self.status_label), (self.action_bar, undo_button),
            (self.action_bar, self.apply_button),
            (self.toolbar, toolbar_content), (self.container, self.toolbar), (self.container, self.content),
            (self.container, self.action_bar), (self.page, self.container)
        ):
            add(box, widget)

    def install(self):
        window, notebook = self.window, self.window.notebook

        # Last, unless the user dragged the tab somewhere else before
        order = config.sections["ui"]["modes_order"]
        position = order.index(self.PAGE_ID) if self.PAGE_ID in order else -1

        window.tabs[self.PAGE_ID] = self
        notebook.insert_page(self.page, self.TITLE, focus_callback=self.on_focus, position=position)
        notebook.get_tab_label(self.page).set_start_icon_name("action-unavailable-symbolic")
        window.set_tab_expand(self.page)

    def remove(self):
        window, notebook = self.window, self.window.notebook

        if notebook.page_num(self.page) != -1:
            if window.current_page_id == self.PAGE_ID:
                # Give the toolbar back before the tab disappears
                pages = [notebook.get_nth_page(i) for i in range(notebook.get_n_pages())]
                notebook.set_current_page(next(
                    (page for page in pages if page is not self.page and page.get_visible()), None
                ) or self.show_search_page())

            notebook.remove_page(self.page)

        window.tabs.pop(self.PAGE_ID, None)

        if self.dialog_widget is not None:
            self.dialog_widget.destroy()
            self.dialog_widget = None

    def show_search_page(self):
        self.window.show_tab(self.window.search_page)
        return self.window.search_page

    def create_dialog(self):
        """Nicotine+ creates the options in its settings dialog. Use one that stays hidden, and
        let it treat the main window as its own, for the questions it asks."""

        from pynicotine.gtkgui.dialogs.pluginsettings import PluginSettings
        from pynicotine.gtkgui.dialogs.preferences import Preferences

        if self.application.preferences is None:
            # Needed to fill in the options, but it doesn't have to be shown
            self.application.preferences = Preferences(self.application)

        dialog = PluginSettings(self.application)
        self.dialog_widget = dialog.widget
        dialog.widget = self.window.widget
        dialog.close = lambda *_args: None
        # Both spellings: plugin_id/plugin_settings up to Nicotine+ 3.3, plugin_name/plugin_metasettings from 3.4
        dialog.plugin_id = dialog.plugin_name = self.plugin.internal_name
        dialog.plugin_settings = dialog.plugin_metasettings = self.plugin.metasettings
        self.dialog = dialog

    def load(self):
        """Show the current settings."""

        from gi.repository import Gtk

        plugin = self.plugin
        page_title = None

        if self.dialog is None:
            self.create_dialog()

        if self.form is not None:
            page_title = self.form.stack.get_visible_child_name()

        add_options = plugin.original_add_options or type(self.dialog)._add_options
        add_options(self.dialog)
        form = SettingsForm(plugin, self.dialog)
        plugin.build_settings_menu(form, self.window, plugin.TAB_PAGES, scrolled=True)

        # Undo and Apply go under the page instead of under the side menu, so the side menu
        # keeps the same height when they are hidden on the detected users and history pages
        layout = form.layout
        page_area = list(layout)[-1]
        layout.remove(page_area)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, hexpand=True, visible=True)
        add(column, page_area)

        self.action_bar.get_parent().remove(self.action_bar)
        self.action_bar.set_margin_start(0)
        self.action_bar.set_margin_end(0)
        self.action_bar.set_margin_bottom(0)
        add(column, self.action_bar)
        add(layout, column)

        for child in list(self.content):
            self.content.remove(child)

        add(self.content, layout)
        self.form = form

        if page_title:
            form.stack.set_visible_child_name(page_title)

        form.stack.connect("notify::visible-child", self.update_action_bar)
        self.update_action_bar()

    def open(self):
        if self.form is not None or self.fallback_view is not None:
            return

        try:
            self.load()
        except Exception as error:
            self.plugin.log("Couldn't show the settings in the Anti-Leecher tab, use Preferences > Plugins: %s",
                            error)
            self.form = None

            for child in list(self.content):
                self.content.remove(child)

            self.fallback_view = BanListView(self.plugin, self.window, self.application)
            add(self.content, self.fallback_view.widget)

    def update_action_bar(self, *_args):
        changed = bool(self.form.get_changes())

        self.action_bar.set_visible(
            changed or self.form.stack.get_visible_child_name() not in self.plugin.LIST_PAGES)
        self.status_label.set_label("Not applied yet" if changed else "")

    def refresh(self, force=False):
        if self.form is not None:
            self.form.refresh(force)

            if self.container.get_mapped():
                self.update_action_bar()

        elif self.fallback_view is not None:
            self.fallback_view.refresh(force)

    def reload(self):
        """The settings were changed in the settings dialog."""
        if self.form is not None:
            self.load()

    def on_focus(self, *_args):
        self.open()
        self.refresh(force=True)

        view = self.fallback_view or self.form.view

        if not view.list_box.get_mapped():
            return False

        view.list_box.grab_focus()
        return True

    def on_apply(self, *_args):
        # Numbers are only updated once their field loses focus
        self.apply_button.grab_focus()
        self.form.save()
        self.update_action_bar()

    def on_undo(self, *_args):
        self.load()

    def destroy(self):
        """Called by Nicotine+ when the main window is destroyed."""
        self.plugin.main_tab = None


def suite_command(plugin, short, args, usage, status=True):
    """The words every plugin's chat command knows. "help": what it can do (usage: pairs of
    words and what they do; "" is the command alone). "status": the lines Telegram Notify's
    /status shows for it, unless status is False (a plugin whose own status says more).
    Returns True when it answered."""

    word = str(args or "").strip().lower()
    name = getattr(plugin, "PLUGIN_NAME", None) or getattr(plugin, "human_name", None) or "/" + short

    if word in ("help", "?"):
        plugin.output("%s, what /%s can do:" % (name, short))

        for words, what in tuple(usage) + (() if not status else (("status", "how it's doing, in a line or two"),)) \
                + (("help", "this list"),):
            plugin.output("  /%s%s: %s" % (short, " " + words if words else "", what))

        return True

    if word == "status" and status:
        lines = plugin.status_lines() if hasattr(plugin, "status_lines") else []

        for line in lines or ["%s: nothing to say yet." % name]:
            plugin.output(line)

        return True

    return False


class Plugin(BasePlugin):

    suite_kind = "anti_leecher"     # how the other plugins find this one (find_plugin())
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
    SETTINGS_WIDTH = 4000       # as big as the screen allows (90% of it), like a tab: it has the most to show
    SETTINGS_HEIGHT = 3000
    MAX_LISTED_BANS = 300        # rows on the detected users page
    CLEANUP_INTERVAL = 86400.0   # seconds between database cleanups

    # Filter on the detected users page: name, label, label of the button that unbans them all
    BAN_FILTERS = (
        ("all", "All", "Unban All…"),
        ("timed", "Timer", "Unban All With Timer…"),
        ("permanent", "Permanent", "Unban All Permanent…"),
    )

    # Ban number filter on the detected users page. The last one includes higher numbers.
    BAN_NUMBERS = ((0, "Any"), (1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th or more"))

    # The Reason filter on Detected users and History: id, label (see reason_kind)
    REASON_FILTERS = (
        ("all", "Any"),
        ("leecher", "Leecher"),
        ("private", "Mostly private"),
        ("spoofed", "Spoofed"),
        ("suspicious", "Suspicious shares"),
        ("folders", "Folder structure"),
        ("no_list", "No share list"),
        ("bot", "Bot"),
        ("hand", "By hand"),
        ("slow", "Slow user"),
    )

    # Sort orders on the detected users page
    BAN_SORT_ORDERS = (
        ("unban", "Unban soonest"),
        ("most_left", "Most time left"),
        ("newest", "Newest ban"),
        ("oldest", "Oldest ban"),
        ("most_bans", "Most bans"),
        ("name", "Name"),
    )

    # Filter on the history page: name, label
    HISTORY_FILTERS = (
        ("all", "All"),
        ("timed", "Timer"),
        ("permanent", "Permanent"),
        ("unbanned", "Unbanned"),
        ("sharing", "Now sharing"),
        ("downloads", "Folder structure"),
    )
    # Saved reason of bans by the folder structure check (the History filter above); the
    # second one is how the first version of the check saved it
    DOWNLOADS_REASON = "Folder structure: "
    DOWNLOADS_REASONS = (DOWNLOADS_REASON, "Downloads folder only: ")

    # Sort orders on the history page
    HISTORY_SORT_ORDERS = (
        ("recent", "Latest activity"),
        ("unban", "Unban soonest"),
        ("most_left", "Most time left"),
        ("newest", "Newest ban"),
        ("oldest", "Oldest ban"),
        ("unbanned", "Recently unbanned"),
        ("most_bans", "Most bans"),
        ("name", "Name"),
    )

    DATABASE_NAME = "anti_leecher.db"
    DURATION_UNITS = {"m": 60.0, "h": 3600.0, "d": 86400.0, "w": 604800.0}

    # Side menu of the settings dialog. Options missing here end up under "Other".
    # Pages of the settings. Every option is on one page only. The pages in ADVANCED_PAGES
    # are only shown when "Advanced settings" is turned on at the bottom of the side menu.
    SETTINGS_PAGES = (
        ("Basics", ("num_files", "num_folders", "ban_leechers", "ignore_leechers", "ban_block_ip",
                    "auto_unban", "check_all_users", "recheck_hours",
                    "enable_sus_detector", "sus_pattern_1000_50", "send_message_to_leechers", "message")),
        ("Lists", ("never_ban", "permanent_bans", "free_folders", "bans_import_mode")),
        ("Ban timer", ("leech_unban", "leech_unban_time", "leech_unban_unit", "leech_escalate",
                       "leech_repeat_lengths", "forget_days")),
        ("Share checks", ("spoof_percent", "size_check", "size_min_gb", "size_check_timeout",
                          "ban_no_share_list", "size_check_upto_files", "size_check_upto_folders",
                          "ban_downloads_only", "downloads_only_percent", "downloads_folder_names")),
        ("Suspicious shares", ("sus_double_check", "sus_divisible_by_25",
                               "sus_more_folders_than_files", "ban_circumvention", "circumvention_window",
                               "sus_custom_patterns")),
        ("Bots", ("sus_username_u13", "bot_username_prefixes", "bot_username_patterns")),
        ("Slow users", ("speed_ban", "speed_ignore", "speed_exempt_buddies", "speed_min", "speed_unit",
                        "speed_period", "speed_period_unit", "speed_require_threshold", "speed_min_downloads",
                        "speed_min_size", "speed_min_size_unit", "speed_unban", "speed_unban_time",
                        "speed_unban_unit", "speed_send_message", "speed_message")),
        ("Other", ("quiet_log", "record_stats", "save_requests", "main_tab", "never_ban_removed", "open_private_chat")),
        ("Detected users", ()),
        ("History", ()),
        ("Statistics", ()),
    )

    # Headings shown above these options, to split up long pages
    # Options kept in the settings but not shown: the plugin keeps the list of detected
    # leechers up to date by itself, and the detected users page manages it
    HIDDEN_OPTIONS = ("detected_leechers", "traders")      # traders: on the Traders page

    # Checking every new user and the size band both deal with users who meet the
    # minimums, so only one of them can be used
    SIZE_BAND_OPTIONS = ("size_check_upto_files", "size_check_upto_folders")

    # Notes shown below these options
    SETTINGS_NOTES = {
        "check_all_users": "Anti-Leecher downloads the share list of everyone who meets your "
                           "minimums and checks it while they download. Only public files count, "
                           "so users who share mostly locked (private) folders are banned, and so"
                           " are users whose share list has far fewer files than they claim "
                           "(spoofing). Only one of this and \"Users who meet the minimums\" (Share"
                           " checks page, shown with Advanced) can be in use, since both deal "
                           "with users who pass your minimums. Set both numbers there to 0 to "
                           "check every new user instead.",
        "leech_unban_unit": "Bots and suspicious shares are always banned forever.",
        "forget_days": "Forgetting someone deletes them from History, along with the files they "
                       "asked for and how much they share. If they leech again, it counts as "
                       "their 1st ban. People who are banned right now are never forgotten. The "
                       "totals on Detected users still count them, and Statistics also only keeps"
                       " this many days. This works even with the ban timer off, since bans still"
                       " end when you unban someone or they start sharing enough.",
        "leech_repeat_lengths": "Example: 7d, 30d, 90d means 7 days the 2nd time, 30 days the 3rd"
                                " time, and 90 days every time after that. Add permanent at the "
                                "end to ban them forever after that instead. Use m for minutes, h"
                                " for hours, d for days and w for weeks. It starts over once they"
                                " share enough.",
        "size_check_upto_folders": "Users who meet your minimums but have fewer files or folders "
                                   "than these numbers get their share list downloaded, and are "
                                   "banned if they share less than the GB set above. With the GB "
                                   "at 0 this does nothing. Not available while every new user is"
                                   " checked; turn that off on the Basics page to use this.",
        "recheck_hours": "Catches people who pass and then remove their shares while Nicotine+ keeps "
                         "running. Their numbers are checked again (and their share list, if every new "
                         "user is checked), which they don't notice.",
        "ban_no_share_list": "Fake clients often never send their share list. Since they can already "
                             "download from you, the connection works, so a missing share list is a "
                             "warning sign. Honest users can miss it now and then, e.g. if they go offline, "
                             "so they get your normal timed ban and are checked again after it.",
        "quiet_log": "Leaves out the lines about users who pass the checks and checks that are still under "
                     "way, so the bans are easy to find. The result of every check that ends in a ban or an "
                     "unban is still logged.",
        "auto_unban": "This lifts the ban, ignore and IP block Anti-Leecher made. It doesn't "
                      "happen on a schedule: their share counts are only checked when Nicotine+ "
                      "gets new numbers for them, such as when you browse their shares, use "
                      "Recheck, or the Soulseek server sends them. While someone is banned, their"
                      " download attempts are turned away before Anti-Leecher sees them, so most "
                      "leechers are checked again when their ban ends and they try to download. "
                      "Permanent bans are never lifted this way.",
        "downloads_folder_names": "A plain name matches a whole folder name anywhere in the path, e.g. "
                                  "complete matches Soulseek Downloads/complete/Artist/Album. Start an "
                                  "entry with re: for a regular expression, searched in the whole path "
                                  "with / between folders, e.g. re:^soulseek downloads/(in)?complete/ or "
                                  "re:download. Neither is case-sensitive. Only checked when their share "
                                  "list is downloaded, so turn on checking every new user (Basics) to "
                                  "check everyone. Some honest users keep their whole library in a folder "
                                  "like these: check History (Folder structure) now and then, and put "
                                  "anyone banned by mistake on the Never ban list.",
        "spoof_percent": "Their claimed numbers come from the Soulseek server. Example: with 50, "
                         "someone who claims 2000 files but whose share list has only 900 is "
                         "banned. Only checked when their share list is downloaded.",
        "size_min_gb": "This lets people under your minimums through if they share big files. Set"
                       " it to 0 if your file and folder minimums should always win.",
        "sus_double_check": "Their share list is downloaded to check their real numbers first. If"
                            " it doesn't arrive in the time set on the Share checks page, they're"
                            " banned anyway.",
        "ban_circumvention": "Fake clients often add a file or two to get past the check.",
        "free_folders": "Write the folder's name as other users see it (the name in Nicotine+'s"
                        " Shares settings, e.g. Books), or its full path on your computer (e.g. "
                        "/data/books). Subfolders are free too. Example: add Books, and someone "
                        "who only takes PDFs from Books is never checked, but as soon as they ask "
                        "for something from another folder, such as Music, they're checked as usual."
                        " To keep a folder inside a free one checked, add it with ! in front "
                        "(e.g. !Books/Private). Choose from Your Shares… does all this for you with"
                        " tick boxes. The speed check on the Slow users page still applies.",
    }

    SETTINGS_HEADINGS = {
        "num_files": "Minimum shares",
        "ban_leechers": "What happens to leechers",
        "leech_unban": "Ban length",
        "leech_escalate": "Repeat leechers",
        "forget_days": "Forgetting users",
        "auto_unban": "Checks",
        "enable_sus_detector": "Suspicious shares",
        "send_message_to_leechers": "Message",
        "never_ban": "Never ban",
        "traders": "Traders",
        "permanent_bans": "Permanent bans",
        "free_folders": "Free folders",
        "speed_require_threshold": "Threshold",
        "speed_unban": "Unban and message",
        "spoof_percent": "Spoofing",
        "size_check": "Share size",
        "size_check_upto_files": "Users who meet the minimums",
        "ban_downloads_only": "Folder structure",
    }

    ADVANCED_PAGES = ("Share checks", "Suspicious shares", "Bots", "Slow users", "Other")
    FIRST_SETTINGS_PAGE = "Basics"
    BACKUP_PAGE = "Other"       # export and import

    # The tab in the main window starts with the list of detected users
    LIST_PAGE = "Detected users"
    HISTORY_PAGE = "History"
    STATS_PAGE = "Statistics"
    IP_PAGE = "IP Blocks"
    TRADERS_PAGE = "Traders"
    LIST_PAGES = (LIST_PAGE, HISTORY_PAGE, STATS_PAGE, IP_PAGE, TRADERS_PAGE)
    # Settings pages without the last two (detected users and history), which come first in the tab
    TAB_PAGES = ((LIST_PAGE, ()), (TRADERS_PAGE, ()), (HISTORY_PAGE, ()), (STATS_PAGE, ()), (IP_PAGE, ()),
                 *SETTINGS_PAGES[:-3])

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.settings = {
            "message": "Sorry, you need to share at least %files% files in %folders% folders to download from me. "
                       "Please share more and try again later.",
            "open_private_chat": False,
            "traders": [],
            "bans_import_mode": "Add to my bans",
            "num_files": 1000,
            "num_folders": 50,
            "send_message_to_leechers": False,
            "ban_leechers": True,
            "ignore_leechers": True,
            "ban_block_ip": True,
            "enable_sus_detector": True,
            "sus_pattern_1000_50": True,
            "sus_custom_patterns": [],
            "sus_divisible_by_25": False,
            "sus_more_folders_than_files": True,
            "ban_circumvention": True,
            "circumvention_window": 10,
            "sus_username_u13": True,
            "bot_username_prefixes": ["slsk-"],
            "bot_username_patterns": [],
            "auto_unban": True,
            "save_requests": True,
            "main_tab": True,
            "detected_leechers": [],
            "leech_unban": True,
            "leech_unban_time": "1",
            "leech_unban_unit": "Hours",
            "leech_ban_expiry": [],  # only read once, to move old timers to the database
            # Filter and sort choices of the detected users and history lists (not shown as options)
            "show_advanced": False,
            "record_stats": True,
            "quiet_log": False,
            "recheck_hours": 24,
            "ban_no_share_list": False,
            "stats_range": "week",
            "stats_min_times": 2,
            "list_filter": "all",
            "list_ban_number": 0,
            "list_reason": "all",
            "list_sort": "unban",
            "history_filter": "all",
            "history_ban_number": 0,
            "history_reason": "all",
            "history_sort": "recent",
            "leech_escalate": True,
            "leech_repeat_lengths": "7d, 30d, 90d",
            "forget_days": 90,
            "never_ban": [],
            "never_ban_removed": False,
            "permanent_bans": [],
            "free_folders": [],
            "size_check": False,
            "check_all_users": True,
            "spoof_percent": 50,
            "sus_double_check": True,
            "size_min_gb": 0,
            "size_check_timeout": 60,
            "size_check_upto_files": 0,
            "size_check_upto_folders": 0,
            "ban_downloads_only": False,
            "downloads_only_percent": 90,
            "downloads_folder_names": ["Downloads", "Download", "Soulseek Downloads", "Nicotine Downloads",
                                       "complete", "completed", "incomplete", "Received Files"],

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

        # Nicotine+ puts the saved settings in later, so these are the defaults
        self.default_settings = copy.deepcopy(self.settings)

        self.commands = {
            "al": {
                "aliases": ["antileecher"],
                "callback": self.al_command,
                "description": "Anti-Leecher: show status, the IP blocks, why a user was caught, ban as a "
                               "leecher, ban permanently, unban or never ban them",
                "parameters": ["<status|ips|why|recheck|leech|ban|unban|never|help>", "[user]"]
            }
        }

        self.metasettings = {
            "message": {
                "description": "Message to send to leechers. %files% and %folders% are replaced "
                               "with your minimums. Each line is sent as a separate message, and "
                               "too many lines may get you temporarily banned for spam.",
                "type": "textview"
            },
            "traders": {
                "description": "Trader List: people who trade files but don't share them. They're banned "
                               "with the reason \"Trader\" for as long as they're on the list (take "
                               "someone off to unban them).",
                "type": "list string"
            },
            "bans_import_mode": {
                "description": "Importing bans from a file:",
                "type": "dropdown",
                "options": ("Add to my bans", "Replace")
            },
            "open_private_chat": {
                "description": "Open a chat tab when a message is sent to a leecher or slow user",
                "type": "bool"
            },
            "num_files": {"description": "Minimum shared files", "type": "int", "minimum": 0},
            "num_folders": {"description": "Minimum shared folders", "type": "int", "minimum": 1},
            "send_message_to_leechers": {"description": "Send leechers a private message telling "
                                                        "them why", "type": "bool"},
            "ban_leechers": {"description": "Ban leechers (they can't download from you)", "type": "bool"},
            "ignore_leechers": {"description": "Ignore leechers (hide their chat messages and "
                                               "don't answer their searches)", "type": "bool"},
            "ban_block_ip": {"description": "Block leechers' IP address (also stops other "
                                            "accounts on the same connection)", "type": "bool"},
            "auto_unban": {
                "description": "Unban leechers early if they start sharing enough",
                "type": "bool"
            },
            "leech_unban": {
                "description": "Unban leechers after a while (off = banned forever)",
                "type": "bool"
            },
            "leech_unban_time": {"description": "Ban them for (0 = forever):", "type": "string"},
            "leech_unban_unit": {
                "description": "Minutes or hours:",
                "type": "dropdown",
                "options": ("Minutes", "Hours")
            },
            "leech_escalate": {
                "description": "Ban repeat leechers for longer",
                "type": "bool"
            },
            "leech_repeat_lengths": {
                "description": "Their next bans, in order:",
                "type": "string"
            },
            "forget_days": {
                "description": "Forget users this many days after their last ban ended (0 = never):",
                "type": "int",
                "minimum": 0
            },
            "never_ban": {
                "description": "Never ban these users. They aren't checked at all.",
                "type": "list string"
            },
            "never_ban_removed": {
                "description": "When you unban someone, also add them to the Never ban list",
                "type": "bool"
            },
            "quiet_log": {
                "description": "Quiet log: only log bans, unbans and problems",
                "type": "bool"
            },
            "record_stats": {
                "description": "Keep statistics of everyone who requests files, for the Statistics page",
                "type": "bool"
            },
            "check_all_users": {
                "description": "Check every new user's share list while they download",
                "type": "bool"
            },
            "spoof_percent": {
                "description": "Count users as spoofing if their share list has less than this % "
                               "of the files or folders they claim (0 = off):",
                "type": "int",
                "minimum": 0,
                "maximum": 100
            },
            "ban_downloads_only": {
                "description": "Ban users whose public files are mostly in these folders, e.g. only "
                               "their downloads folder (counted as leechers, with the usual timed bans)",
                "type": "bool"
            },
            "downloads_only_percent": {
                "description": "Ban them if at least this % of their public files are in these folders:",
                "type": "int",
                "minimum": 50,
                "maximum": 100
            },
            "downloads_folder_names": {
                "description": "Folder names, or re: and a regular expression",
                "type": "list string"
            },
            "sus_double_check": {
                "description": "Double check suspicious users before banning them",
                "type": "bool"
            },
            "size_check": {
                "description": "When someone has too few files or folders, download their share "
                               "list before banning them, to record how much they share",
                "type": "bool"
            },
            "size_min_gb": {
                "description": "Let them download anyway if they share at least this many GB (0 ="
                               " never, only record the size):",
                "type": "int",
                "minimum": 0,
                "maximum": 1000000
            },
            "recheck_hours": {
                "description": "Check users who passed again after this many hours, the next time they "
                               "download (0 = only once until Nicotine+ restarts):",
                "type": "int",
                "minimum": 0,
                "maximum": 8760
            },
            "ban_no_share_list": {
                "description": "Also ban users who meet the minimums if their share list doesn't arrive in time",
                "type": "bool"
            },
            "size_check_timeout": {
                "description": "Wait this many seconds for a share list. Users under your "
                               "minimums or with suspicious shares are banned if it doesn't "
                               "arrive in time:",
                "type": "int",
                "minimum": 10,
                "maximum": 600
            },
            "size_check_upto_files": {
                "description": "Also check users who meet the minimums but have fewer than this "
                               "many files (0 = off):",
                "type": "int",
                "minimum": 0
            },
            "size_check_upto_folders": {
                "description": "…or fewer than this many folders (0 = off):",
                "type": "int",
                "minimum": 0
            },
            "permanent_bans": {
                "description": "Ban these users forever. Sharing enough doesn't unban them. To "
                               "let someone back, remove their name here, unban them, or add them"
                               " to Never ban.",
                "type": "list string"
            },
            "free_folders": {
                "description": "Anyone can download from these shared folders without being "
                               "checked",
                "type": "list string"
            },
            "save_requests": {
                "description": "Remember which files caught users tried to download (shown in "
                               "Detected users and History)",
                "type": "bool"
            },
            "main_tab": {
                "description": "Show the Anti-Leecher tab in the main window",
                "type": "bool"
            },
            "detected_leechers": {
                "description": "Detected leechers",
                "type": "list string"
            },
            "enable_sus_detector": {"description": "Ban suspicious sharing patterns (also turns "
                                                   "on the checks on the Suspicious shares page)", "type": "bool"},
            "sus_pattern_1000_50": {
                "description": "Ban users sharing exactly 1000 files in 50 folders (a common fake share)",
                "type": "bool"
            },
            "sus_custom_patterns": {
                "description": "Also ban these exact counts, written as files/folders (e.g. "
                               "1500/75)",
                "type": "list string"
            },
            "sus_divisible_by_25": {
                "description": "Ban users whose file and folder counts are both multiples of 25 "
                               "(e.g. 150/25, 1000/100)",
                "type": "bool"
            },
            "sus_more_folders_than_files": {
                "description": "Ban users with more folders than files",
                "type": "bool"
            },
            "ban_circumvention": {
                "description": "Keep suspicious users banned if they change their counts right "
                               "after being caught",
                "type": "bool"
            },
            "circumvention_window": {
                "description": "Counts as \"right after\" within this many seconds:",
                "type": "int",
                "minimum": 1
            },
            "sus_username_u13": {
                "description": "Ban 13-character usernames starting with 'u' as bots",
                "type": "bool"
            },
            "bot_username_prefixes": {
                "description": "Ban usernames starting with any of these as bots (e.g. optbatch, "
                               "musicpilot, slsk-):",
                "type": "list string"
            },
            "bot_username_patterns": {
                "description": "Ban usernames matching these patterns as bots (regular "
                               "expressions, for experts; capital letters matter):",
                "type": "list string"
            },

            # Minimum speed check
            "speed_ban": {
                "description": "Ban users who download from you too slowly",
                "type": "bool"
            },
            "speed_ignore": {
                "description": "Ignore users who download from you too slowly",
                "type": "bool"
            },
            "speed_period": {"description": "Measure their average speed over:", "type": "string"},
            "speed_period_unit": {
                "description": "Seconds, minutes or hours:",
                "type": "dropdown",
                "options": ("Seconds", "Minutes", "Hours")
            },
            "speed_min": {"description": "Slowest speed allowed:", "type": "string"},
            "speed_unit": {
                "description": "KB/s or MB/s:",
                "type": "dropdown",
                "options": ("KB/s", "MB/s")
            },
            "speed_exempt_buddies": {"description": "Never ban buddies for being slow", "type": "bool"},
            "speed_require_threshold": {
                "description": "Only check the speed of users who have a lot queued",
                "type": "bool"
            },
            "speed_min_downloads": {"description": "…at least this many downloads queued:", "type": "int", "minimum": 0},
            "speed_min_size": {"description": "…or at least this much queued in total:", "type": "string"},
            "speed_min_size_unit": {
                "description": "MB or GB:",
                "type": "dropdown",
                "options": ("MB", "GB")
            },
            "speed_unban": {
                "description": "Unban slow users after a while (only bans for being slow)",
                "type": "bool"
            },
            "speed_unban_time": {"description": "Unban them after:", "type": "string"},
            "speed_unban_unit": {
                "description": "Minutes or hours:",
                "type": "dropdown",
                "options": ("Minutes", "Hours")
            },
            "speed_send_message": {
                "description": "Send slow users a private message (works even with ban and ignore"
                               " off)",
                "type": "bool"
            },
            "speed_message": {
                "description": "Message to send to slow users:",
                "type": "textview"
            }
        }

        self.probed_users = {}
        self.checked_at = OrderedDict()     # user -> monotonic time their check started, for rechecks

        # Users whose share list was requested before deciding on a ban:
        # user -> (monotonic time of the request, files, folders from the server, why: "low" for
        #          too few files/folders, "band" if they meet the minimums but the size is in question,
        #          "suspicious" for a suspicious pattern that is being double checked)
        self.size_checks = {}
        self.private_counts = {}        # user -> (files, folders) in locked folders, while checking them
        self.last_counts = {}           # user -> (files, folders) last judged, for the statistics
        self.share_list_hooked = False  # True while listening to share lists ourselves

        # Files users queued recently, saved to the database if they get caught
        self.recent_requests = OrderedDict()   # user -> deque of (time, virtual path)
        self.requests_version = 0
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
        self.known_permanent = set()    # same for the permanent bans list
        self.known_traders = set()      # same for the Trader List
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
        self.resized_dialog = None  # (dialog, original width, original height)
        self.dialog_form = None    # settings being edited in the settings dialog
        self.main_tab = None       # tab in the main window
        self.tab_failed = False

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

        try:
            # Nicotine+ tells plugins only the total of public and locked folders, so read
            # the share lists ourselves. Runs after Nicotine+'s own handler.
            events.connect("shared-file-list-response", self.on_share_list)
            self.share_list_hooked = True
        except Exception as error:
            self.log("Can't read share lists, locked folders count as shared: %s", error)

        self.known_leechers = set(self.settings["detected_leechers"])
        self.known_permanent = self.get_permanent_names()
        self.known_traders = set()      # the Trader List as last applied: who was taken off it
        self.last_tick = time.monotonic()
        self.timer_id = events.schedule(delay=self.CHECK_INTERVAL, callback=self.tick, repeat=True)
        self.update_main_tab()

    def disable(self):
        if self.timer_id is not None:
            events.cancel_scheduled(self.timer_id)
            self.timer_id = None

        if self.share_list_hooked:
            try:
                events.disconnect("shared-file-list-response", self.on_share_list)
            except (KeyError, ValueError):
                pass

            self.share_list_hooked = False

        self.remove_main_tab()
        self.remove_settings_menu()
        self.user_states.clear()
        self.offsets.clear()
        self.messaged_users.clear()

        if self.database is not None:
            self.database.close()
            self.database = None

    # Database #

    def get_database_path(self):
        """Path in the Nicotine+ data folder, where updating the plugin can't delete it.
        Moves the database there from the plugin folder, where earlier versions kept it."""

        path = os.path.join(config.data_folder_path, self.DATABASE_NAME)
        old_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), self.DATABASE_NAME)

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
            self.log("Couldn't move the database to the Nicotine+ data folder, using %s: %s", (old_path, error))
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

    def is_banned_as_leecher(self, user):
        return self.database.is_active(user, "leecher")

    NEXT_BAN = "next"
    PERMANENT_BAN = "permanent"

    def get_ban_choices(self):
        """[(choice, label)] for banning by hand: the next ban in line, each ban in the
        ban timer's order, and a permanent ban."""

        choices = []

        if self.settings["leech_unban"]:
            repeats = len(self.get_repeat_lengths()) if self.settings["leech_escalate"] else 0

            for level in range(1, repeats + 2):
                seconds = self.get_leech_ban_seconds(level)

                if seconds is None:
                    choices.append((level, "%s ban (no end date)" % self.ordinal(level)))
                    break

                choices.append((level, "%s ban (%s)" % (self.ordinal(level), self.friendly_duration(seconds))))

        choices.append((self.PERMANENT_BAN, "Permanent (stays banned until you unban them)"))
        return choices

    def get_next_ban_choice(self, users):
        """The ban picked in the Ban a User box: the first named user's next ban (1st, 2nd…
        and permanent after the last). Everyone named gets the ban that is picked."""

        levels = [choice for choice, _label in self.get_ban_choices() if isinstance(choice, int)]

        if not users:
            return levels[0] if levels else self.PERMANENT_BAN

        user = users[0]

        if self.is_permanently_banned(user):
            return self.PERMANENT_BAN

        if not levels:
            return self.PERMANENT_BAN

        record = self.database.get(user, "leecher") if self.database is not None else None
        offences = (record["offences"] if record is not None else 0) + 1
        return offences if offences <= levels[-1] else self.PERMANENT_BAN

    @staticmethod
    def friendly_duration(seconds):
        for size, name, smallest in ((86400, "day", 2), (3600, "hour", 1), (60, "minute", 1)):
            if seconds >= size * smallest:
                value = seconds / size
                text = "%d" % value if value == int(value) else "%.1f" % value
                return "%s %s%s" % (text, name, "" if text == "1" else "s")

        return "%d seconds" % seconds

    MAX_NOTE_LENGTH = 200

    @classmethod
    def clean_note(cls, note):
        return " ".join(str(note or "").split())[:cls.MAX_NOTE_LENGTH]

    def set_note(self, user, note, only_if_given=False):
        """Set the note shown under a user's status; an empty note removes it. Returns
        False if nothing changed."""

        note = self.clean_note(note)
        record = self.get_reason_record(user)

        if record is None or (only_if_given and not note) or note == record["note"]:
            return False

        self.database.set_note(user, record["category"], note)
        self.database.add_event(user, record["category"], "note", note or "removed")
        self.refresh_views(force=True)
        return True

    def get_reason_record(self, user):
        """The record whose reason the lists show: the leecher one, else the slow one."""

        if self.database is None:
            return None

        return self.database.get(user, "leecher") or self.database.get(user, "slow")

    def ban_as_leecher(self, user, choice=NEXT_BAN, note=""):
        """Ban by hand the same way as a caught leecher, as the next ban in line, a chosen
        ban (1st, 2nd…) or permanently. Changes the ban of someone already banned. Returns
        a description of the ban, or None if nothing changed."""

        user = user.strip()

        if not user or self.database is None:
            return None

        if choice == self.PERMANENT_BAN:
            if self.is_permanently_banned(user):
                return None

            self.ban_permanently([user])
            self.set_note(user, note, only_if_given=True)
            return "a permanent ban"

        record = self.database.get(user, "leecher")
        active = record is not None and record["active"]

        if choice == self.NEXT_BAN:
            if active:
                return None

            offences = (record["offences"] if record is not None else 0) + 1
        else:
            offences = int(choice)

        # Asking for a ban overrides an earlier Never ban or permanent ban
        self.settings["never_ban"][:] = [entry for entry in self.settings["never_ban"]
                                         if entry.strip() != user]
        self.remove_permanent_bans([user])
        self.known_permanent.discard(user)

        seconds = self.get_leech_ban_seconds(offences)
        length = "no end date" if seconds is None else self.friendly_duration(seconds)
        description = "their %s ban (%s)" % (self.ordinal(offences), length)

        if active:
            expires_at = None if seconds is None else time.time() + seconds
            self.database.save(user, "leecher", record["reason"], offences, expires_at,
                               record["banned"], record["ignored"])
            self.database.add_event(user, "leecher", "changed", "Changed by hand to %s" % description)
            self.log("Changed the ban of %s to %s.", (user, description))
        else:
            self.punish(user, "Banned by hand", "Banned by hand", timed=True, count_in_stats=False,
                        offences=offences)

        self.set_note(user, note, only_if_given=True)

        self.refresh_views(force=True)
        return description

    def is_banned_by_plugin(self, user):
        return self.database.is_active(user, "leecher") or self.database.is_active(user, "slow")

    def add_never_ban(self, users):
        added = [user for user in dict.fromkeys(users) if not self.is_never_ban(user)]
        self.settings["never_ban"].extend(added)
        self.remove_permanent_bans(users)

        # Lifts their bans
        self.process_never_ban()
        self.refresh_views(force=True)
        return added

    # Permanent bans #

    PERMANENT_REASON = "Banned permanently by hand"

    def get_permanent_names(self):
        return {entry.strip() for entry in self.settings["permanent_bans"] if entry.strip()}

    def is_permanently_banned(self, user):
        return any(user == entry.strip() for entry in self.settings["permanent_bans"])

    def remove_permanent_bans(self, users):
        users = set(users)
        self.settings["permanent_bans"][:] = [
            entry for entry in self.settings["permanent_bans"] if entry.strip() not in users]

    def ban_permanently(self, users):
        """Ban by hand with no timer. Unlike detected leechers, they stay banned when they
        start sharing enough. Unban, or adding them to the Never ban list, lets them back."""

        users = list(dict.fromkeys(users))

        # Asking for a ban overrides an earlier Never ban
        self.settings["never_ban"][:] = [entry for entry in self.settings["never_ban"]
                                         if entry.strip() not in users]

        for user in users:
            if not self.is_permanently_banned(user):
                self.settings["permanent_bans"].append(user)

        self.process_permanent_bans()
        self.refresh_views(force=True)

    TRADER_REASON = "Trader: trades files, doesn't share"

    def get_trader_names(self):
        return {entry.strip() for entry in self.settings["traders"] if entry.strip()}

    def trader_rows(self):
        rows = []

        for user in sorted(self.get_trader_names(), key=str.lower):
            record = self.database.get(user, "leecher")
            rows.append({"user": user, "note": (record["note"] if record is not None else "") or ""})

        return rows

    def add_trader(self, user, note=""):
        """Puts someone on the Trader List by hand, with a note, and bans them now."""

        user = user.strip()

        if not user or self.database is None:
            return

        self.settings["never_ban"][:] = [entry for entry in self.settings["never_ban"] if entry.strip() != user]

        if user not in self.get_trader_names():
            self.settings["traders"].append(user)

        self.process_traders()

        if note:
            self.database.set_note(user, "leecher", note)

        self.refresh_views(force=True)

    def set_trader_note(self, user, note):
        if self.database is not None and self.database.get(user, "leecher") is not None:
            self.database.set_note(user, "leecher", note.strip())

    def remove_trader(self, user):
        self.settings["traders"][:] = [entry for entry in self.settings["traders"] if entry.strip() != user]
        self.process_traders()
        self.refresh_views(force=True)

    def process_traders(self):
        """Ban everyone on the Trader List who isn't banned yet, with the reason Trader, for as
        long as they're on it. Users taken off the list are unbanned."""

        current = self.get_trader_names()
        removed = self.known_traders - current
        self.known_traders = current
        gone = [user for user in removed
                if (lambda record: record is not None and record["active"] and
                    record["reason"] == self.TRADER_REASON)(self.database.get(user, "leecher"))]

        if gone:
            self.log("Removed from the Trader List: %s.", ", ".join(sorted(gone)))
            self.unban_users(gone)

        for user in sorted(current):
            if self.is_never_ban(user):
                continue

            record = self.database.get(user, "leecher")

            if record is not None and record["active"] and record["expires_at"] is None:
                continue        # banned for good already (a trader, or permanently)

            self.apply_permanent_ban(user, record, self.TRADER_REASON)

    def process_permanent_bans(self):
        """Ban users on the permanent ban list who aren't banned permanently yet, including
        users added in the settings and users whose ban had a timer. Users removed from the
        list in the settings are unbanned."""

        current = self.get_permanent_names()
        removed = self.known_permanent - current
        self.known_permanent = current

        # Unban, Never ban and the detected leechers list already lifted their own removals
        still_banned = []

        for user in removed:
            record = self.database.get(user, "leecher")

            if record is not None and record["active"] and record["expires_at"] is None:
                still_banned.append(user)

        if still_banned:
            self.log("Removed from the permanent bans list: %s.", ", ".join(sorted(still_banned)))
            self.unban_users(still_banned)

        for entry in list(self.settings["permanent_bans"]):
            user = entry.strip()

            if not user or self.is_never_ban(user):
                continue

            record = self.database.get(user, "leecher")

            if record is not None and record["active"] and record["expires_at"] is None:
                continue

            self.apply_permanent_ban(user, record)

    def apply_permanent_ban(self, user, record, reason=None):
        network_filter = self.core.network_filter
        network_filter.ban_user(user)
        actions = ["banned"]

        if self.settings["ignore_leechers"]:
            network_filter.ignore_user(user)
            actions.append("ignored")

        if self.settings["ban_block_ip"]:
            network_filter.ban_user_ip(user)
            actions.append("IP blocked")

        self.probed_users[user] = "processed_leecher"
        self.pattern_flagged.pop(user, None)

        if user not in self.settings["detected_leechers"]:
            self.settings["detected_leechers"].append(user)

        self.known_leechers.add(user)

        was_active = record is not None and record["active"]
        offences = record["offences"] if record is not None else 0

        # Turning a timed ban into a permanent one isn't a new offence
        reason = reason or self.PERMANENT_REASON
        self.database.save(user, "leecher", reason, offences if was_active else offences + 1, None)
        self.database.add_event(user, "leecher", "caught", reason)

        self.log("%s: %s. Action: %s.", (reason, user, ", ".join(actions)))

    @staticmethod
    def format_time(timestamp):
        if not timestamp:
            return "before this was recorded"

        local = time.localtime(timestamp)
        now = time.localtime()

        if local[:3] == now[:3]:
            return time.strftime("today %H:%M", local)

        if local.tm_year == now.tm_year:
            return time.strftime("%a %d %b %H:%M", local)

        return time.strftime("%d %b %Y", local)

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
            if dialog_plugin(dialog) != plugin.internal_name:
                # The same window now shows another plugin's settings: our lists aren't in it any more
                if plugin.dialog_form is not None and plugin.dialog_form.dialog is dialog:
                    plugin.dialog_form = None

                return

            plugin.dialog_form = None

            try:
                form = SettingsForm(plugin, dialog)
                plugin.build_settings_menu(form, dialog, plugin.SETTINGS_PAGES)
                add(dialog.primary_container, form.layout)
                plugin.dialog_form = form
                plugin.enlarge_dialog(dialog)
            except Exception as error:
                plugin.log("Couldn't build the settings side menu, using the normal list: %s", error)
                original(dialog, *args, **kwargs)
                plugin.dialog_form = SettingsForm(plugin, dialog)

        def on_ok(dialog, *args, **kwargs):
            if dialog_plugin(dialog) != plugin.internal_name:
                original_on_ok(dialog, *args, **kwargs)
                return

            # The dialog saves its lists as they are shown
            plugin.dialog_form.sync()
            original_on_ok(dialog, *args, **kwargs)

            if plugin.main_tab is not None:
                plugin.main_tab.reload()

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

        if self.resized_dialog is not None:
            names = type(self.resized_dialog[0]).__dict__.get("plugin_uncapped_names")

            if names is not None:
                names.discard(self.internal_name)

        self.restore_dialog_size()
        self.dialog_form = None

    def enlarge_dialog(self, dialog):
        self.resized_dialog = (dialog, dialog.default_width, dialog.default_height)
        dialog.default_width, dialog.default_height = fit_screen(self.SETTINGS_WIDTH, self.SETTINGS_HEIGHT)

        # Bigger than the Preferences window behind it, if that's smaller
        names = type(dialog).__dict__.get("plugin_uncapped_names")

        if names is None:
            names = set()
            type(dialog).plugin_uncapped_names = names

        names.add(self.internal_name)
        uncap_settings_window(dialog)

    def restore_dialog_size(self):
        if self.resized_dialog is not None:
            dialog, dialog.default_width, dialog.default_height = self.resized_dialog
            self.resized_dialog = None

    @staticmethod
    def ordinal(number):
        suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
        return "%d%s" % (number, suffix)

    def format_ban_status(self, record):
        expires_at = record["expires_at"]

        if not self.is_punished(record["user"]):
            return "Not banned"

        if expires_at is None:
            return "Permanently banned (by hand)" if self.is_permanently_banned(record["user"]) else \
                "Permanently banned"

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

    def unban_users(self, users, add_to_never_ban=False):
        """Lift every ban/ignore this plugin made for these users. Like removing them from
        the detected leechers list, they are left alone for the rest of the session."""

        self.remove_permanent_bans(users)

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

        self.refresh_views(force=True)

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

    # Export and import #

    EXPORTED_LISTS = (
        ("never_ban", "Never ban"),
        ("permanent_bans", "permanent bans"),
        ("free_folders", "free folders"),
        ("bot_username_prefixes", "bot names"),
        ("bot_username_patterns", "bot name patterns"),
        ("sus_custom_patterns", "suspicious share patterns"),
        ("downloads_folder_names", "folder structures"),
    )
    EXPORT_FORMAT = "anti-leecher-lists"     # older files: only the lists above
    CONFIG_FORMAT = "anti-leecher-config"    # every setting
    MAX_IMPORT_SIZE = 5 * 1024 * 1024

    # Not exported: who is banned lives in the database, which is backed up separately
    NOT_EXPORTED = ("detected_leechers",)
    # Settings without an option on any page, also exported
    HIDDEN_EXPORTED = ("show_advanced", "stats_range", "stats_min_times", "list_filter", "list_ban_number", "list_sort",
                       "history_filter", "history_ban_number", "history_sort", "list_reason", "history_reason")

    def build_backup_row(self, form, parent, page):
        from gi.repository import Gtk

        row = Gtk.Box(spacing=12, margin_top=12, visible=True)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, visible=True)
        label = Gtk.Label(
            label="Export or import all Anti-Leecher settings and lists",
            xalign=0, wrap=True, visible=True)
        form.backup_database = Gtk.CheckButton(
            label="Also back up the ban database (timers, history, files wanted, share sizes)",
            active=True, visible=True)
        export_button = Gtk.Button(label="Export…", valign=Gtk.Align.CENTER, visible=True)
        import_button = Gtk.Button(label="Import…", valign=Gtk.Align.CENTER, visible=True)
        export_button.connect("clicked", self.on_export, form, parent)
        import_button.connect("clicked", self.on_import, form, parent)

        add(text, label)
        add(text, form.backup_database)

        for widget in (text, export_button, import_button):
            add(row, widget)

        add(page, row)

    # Free folders picker #

    def build_free_folders_row(self, form, parent, page):
        from gi.repository import Gtk

        row = Gtk.Box(spacing=12, margin_end=12, visible=True)
        label = Gtk.Label(label="Or pick them from the folders you share:", xalign=0, hexpand=True,
                          visible=True)
        button = Gtk.Button(label="Choose from Your Shares…", valign=Gtk.Align.CENTER, visible=True)
        button.connect("clicked", self.on_choose_free_folders, form, parent)

        add(row, label)
        add(row, button)
        add(page, row)

    def get_public_shares(self):
        """(name other users see, path on this computer) of every public shared folder."""

        try:
            shares = self.core.shares.get_shared_folders()[0]
        except Exception:
            shares = self.config.sections["transfers"]["shared"]

        return [(share[0], share[1]) for share in shares if len(share) >= 2 and share[0]]

    def on_choose_free_folders(self, _button, form, parent):
        from pynicotine.gtkgui.widgets.dialogs import OptionDialog

        shares = self.get_public_shares()

        if not shares:
            self.show_message(parent, "No Shared Folders",
                              "You don't share any public folders yet. Add them in Nicotine+'s "
                              "Preferences, under Shares.")
            return

        picker = FreeFolderPicker(self, shares, form.read("free_folders"))
        dialog = OptionDialog(
            **dialog_owner(OptionDialog, parent),
            title="Free Folders",
            message="Tick the folders anyone can download from without being checked. Ticking a "
                    "folder ticks everything in it. Open a folder with the arrow and untick a "
                    "folder inside it to keep that one checked. A dash means some folders inside "
                    "are set differently. Click Apply afterwards to keep the change.",
            buttons=[("cancel", "_Cancel"), ("ok", "_OK")],
            callback=self.on_choose_free_folders_response,
            callback_data=(form, picker)
        )
        add(dialog.container, picker.widget)
        dialog.container.set_visible(True)
        dialog.present()

    def on_choose_free_folders_response(self, _dialog, _response_id, data):
        form, picker = data
        treeview = form.dialog.option_widgets["free_folders"]

        for _row_id, iterator in list(treeview.iterators.items()):
            if treeview.get_row_value(iterator, "description").strip() not in picker.entries:
                treeview.remove_row(iterator)

        self.add_list_entries(treeview, form.read("free_folders"), picker.entries)

    # Settings check #

    def build_settings_check(self, form):
        """Warning box shown above every page, only while a setting needs a look."""

        from gi.repository import Gtk

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_bottom=12, margin_end=12,
                      visible=False)
        heading = Gtk.Label(label="⚠ Check these settings", xalign=0, visible=True)
        heading.get_style_context().add_class("heading")
        form.settings_check_label = Gtk.Label(xalign=0, wrap=True, visible=True)
        add(box, heading)
        add(box, form.settings_check_label)
        form.settings_check = box
        self.update_settings_check(form)
        return box

    def update_settings_check(self, form):
        """Show the settings that don't do what people would expect, as shown in the form
        (including changes that weren't applied yet)."""

        values = dict(self.settings)

        for name in form.dialog.option_widgets:
            try:
                values[name] = form.read(name)
            except Exception:  # pylint: disable=broad-except
                pass

        problems = self.find_setting_problems(values)
        label = form.settings_check_label
        text = "\n".join("• " + problem for problem in problems)

        if label.get_label() != text:
            label.set_label(text)

        if form.settings_check.get_visible() != bool(problems):
            form.settings_check.set_visible(bool(problems))

    def find_setting_problems(self, values):
        """Plain-language warnings about settings that combine in surprising ways."""

        def number(name):
            return self._to_float(values.get(name, 0))

        problems = []
        min_gb = number("size_min_gb")
        band = number("size_check_upto_files") > 0 or number("size_check_upto_folders") > 0

        if not values.get("ban_leechers") and not values.get("ignore_leechers") and not values.get("ban_block_ip"):
            problems.append("Ban, ignore and block IP are all off, so leechers are only written to the log.")

        if number("num_files") <= 0 and number("num_folders") <= 0:
            problems.append("The minimum files and folders are both 0, so nobody counts as a leecher.")

        if values.get("size_check") and min_gb > 0:
            problems.append(
                "Share checks: people under your minimums who share at least %g GB are let through. "
                "Set the GB to 0 if your minimums should always win." % min_gb)

        if band and values.get("check_all_users"):
            problems.append(
                "Share checks: \"Users who meet the minimums\" is ignored while every new user is checked.")
        elif band and min_gb <= 0:
            problems.append(
                "Share checks: \"Users who meet the minimums\" does nothing while the GB is 0.")

        if values.get("ban_no_share_list") and not values.get("check_all_users") and not band:
            problems.append(
                "Share checks: banning users whose share list doesn't arrive does nothing unless every new "
                "user is checked (Basics) or \"Users who meet the minimums\" is set.")

        if values.get("send_message_to_leechers") and not str(values.get("message", "")).strip():
            problems.append("Messages to leechers are on, but the message is empty.")

        if values.get("leech_unban") and values.get("leech_escalate"):
            invalid = [entry.strip() for entry in str(values.get("leech_repeat_lengths", "")).split(",")
                       if entry.strip() and entry.strip().lower() not in ("permanent", "forever")
                       and not re.fullmatch(r"(\d+(?:\.\d+)?)\s*([mhdw])", entry.strip().lower())]

            if invalid:
                problems.append(
                    "Ban timer: \"%s\" in their next bans isn't understood and is skipped. Use for "
                    "example 7d, 30d, 90d or permanent." % ", ".join(invalid))

        # Text fields that should hold a number: anything else counts as 0, which can mean
        # "forever" (a typo like "2h" would make every timed ban permanent)
        unban_time = values.get("leech_unban_time")

        if values.get("leech_unban") and (not self._is_number(unban_time) or self._to_float(unban_time) < 0):
            problems.append(
                "Ban timer: \"%s\" isn't a number of 0 or more, so bans last forever. Write just the "
                "number (e.g. 1) and pick minutes or hours below it, or 0 to ban forever on purpose."
                % str(unban_time if unban_time is not None else "").strip())

        if values.get("speed_ban") or values.get("speed_ignore"):
            if self._to_float(values.get("speed_min", 0)) <= 0:
                problems.append("Slow users: the slowest speed allowed is 0, so nobody is too slow.")

            if self._to_float(values.get("speed_period", 0)) <= 0:
                problems.append(
                    "Slow users: \"Measure their average speed over\" must be a number above 0, so the "
                    "speed check is off.")

            if values.get("speed_require_threshold") and not self._is_number(values.get("speed_min_size")):
                problems.append(
                    "Slow users: \"%s\" queued in total isn't a number, so it counts as 0."
                    % str(values.get("speed_min_size", "")).strip())

            if values.get("speed_unban") and not self._is_number(values.get("speed_unban_time")):
                problems.append(
                    "Slow users: \"%s\" in \"Unban them after\" isn't a number, so slow users stay banned."
                    % str(values.get("speed_unban_time", "")).strip())

        if values.get("enable_sus_detector"):
            invalid = [entry for entry in values.get("sus_custom_patterns") or []
                       if not re.fullmatch(r"\d+/\d+", str(entry).replace(" ", ""))]

            if invalid:
                problems.append(
                    "Suspicious shares: \"%s\" isn't understood and is skipped. Write the counts as "
                    "files/folders, e.g. 1500/75." % "\", \"".join(invalid))

        invalid = []

        for entry in values.get("bot_username_patterns") or []:
            try:
                re.compile(str(entry).strip())
            except re.error:
                invalid.append(str(entry))

        if invalid:
            problems.append(
                "Bots: the pattern \"%s\" isn't a valid regular expression and is skipped."
                % "\", \"".join(invalid))

        for entry, why in folder_rules(values.get("downloads_folder_names") or [])[1]:
            problems.append("Share checks: the folder structure \"%s\" %s and is skipped." % (entry, why))

        return problems

    @staticmethod
    def _is_number(value):
        try:
            float(str(value).strip().replace(",", "."))
        except (TypeError, ValueError):
            return False

        return True

    # Lists of people you chose by hand, kept when resetting
    KEPT_ON_RESET = ("detected_leechers", "never_ban", "permanent_bans", "free_folders")

    def build_reset_row(self, form, parent, page):
        from gi.repository import Gtk

        row = Gtk.Box(spacing=12, margin_top=24, margin_end=12, visible=True)
        label = Gtk.Label(
            label="Put every option back to the recommended setup. Your Never ban and Permanent bans lists, "
                  "bans and history are kept.",
            xalign=0, wrap=True, hexpand=True, visible=True)
        label.get_style_context().add_class("dim-label")
        button = Gtk.Button(label="Reset to Defaults…", valign=Gtk.Align.CENTER, visible=True)
        button.connect("clicked", self.on_reset_defaults, form, parent)

        add(row, label)
        add(row, button)
        add(page, row)

    def on_reset_defaults(self, _button, form, parent):
        from pynicotine.gtkgui.widgets.dialogs import OptionDialog

        OptionDialog(
            **dialog_owner(OptionDialog, parent),
            title="Reset to Defaults",
            message="Put every option on every page back to the recommended setup? Your Never ban and "
                    "Permanent bans lists, bans and history are kept. You can look through the pages "
                    "before clicking Apply, or Undo to go back.",
            destructive_response_id="ok",
            callback=self.on_reset_defaults_response,
            callback_data=(form, parent)
        ).present()

    def on_reset_defaults_response(self, _dialog, _response_id, data):
        form, parent = data
        changed = self.reset_to_defaults(form)

        if not changed:
            self.show_message(parent, "Already the Defaults", "Every option is already set to the default.")

    MARKED_TYPES = ("int", "integer", "float", "bool", "dropdown", "radio")

    def changed_mark(self, form, name):
        """Under a number, switch or choice you changed: its default, and ↺ Default to put it
        back in the form (saved with the rest). As in the other plugins' settings. None if
        it's as the default (or a list or text: no sensible default)."""

        from gi.repository import Gtk

        data = self.metasettings.get(name) or {}
        default = self.default_settings.get(name)

        if data.get("type") not in self.MARKED_TYPES or name not in self.default_settings \
                or name in self.KEPT_ON_RESET or self.settings.get(name) == default:
            return None

        def shown(value):
            if data.get("type") == "bool":
                return "on" if value else "off"
            if data.get("type") == "radio":
                choices = data.get("options") or []
                return choices[value] if isinstance(value, int) and 0 <= value < len(choices) else str(value)
            return str(value)

        box = Gtk.Box(spacing=8, margin_start=6, visible=True)
        label = Gtk.Label(label="✎ Changed · the default is %s" % shown(default), xalign=0, visible=True)
        label.get_style_context().add_class("dim-label")
        button = Gtk.Button(label="↺ Default", visible=True, tooltip_text="Back to the default (saved with the rest)")

        def on_default(*_args):
            widget = form.dialog.option_widgets.get(name)

            if widget is not None:
                self.set_option(widget, form.read(name), default)
                label.set_label("↺ Back to the default (%s): saved with the rest" % shown(default))
                button.set_visible(False)

        button.connect("clicked", on_default)

        for widget in (label, button):
            (box.append if hasattr(box, "append") else box.add)(widget)

        return box

    def reset_to_defaults(self, form):
        """Shows the default of every option in the form, like an import. Nothing is saved
        until the user clicks Apply. Returns how many options changed."""

        changed = 0

        for name, widget in form.dialog.option_widgets.items():
            if name in self.KEPT_ON_RESET or name not in self.default_settings:
                continue

            current = form.read(name)
            default = self.default_settings[name]

            if current == default:
                continue

            if isinstance(current, list):
                widget.clear()
                self.add_list_entries(widget, [], default)
                changed += 1

            elif self.set_option(widget, current, default):
                changed += 1

        return changed

    def show_message(self, parent, title, message):
        from pynicotine.gtkgui.widgets.dialogs import MessageDialog
        MessageDialog(**dialog_owner(MessageDialog, parent), title=title, message=message).present()

    BANS_COLUMNS = ("user", "kind", "reason", "ban number", "ends", "permanent", "note")

    def bans_rows(self, notes=True, only=None):
        """Everyone banned now, as rows of BANS_COLUMNS. only: "permanent" (no end date, not
        traders) or "traders"."""

        rows = []

        for record in self.database.get_active():
            trader = record["reason"] == self.TRADER_REASON

            if only == "traders" and not trader or \
                    only == "permanent" and (trader or record["expires_at"] is not None):
                continue

            expires_at = record["expires_at"]
            rows.append({"user": record["user"], "kind": record["category"], "reason": record["reason"],
                         "ban number": record["offences"],
                         "ends": "" if expires_at is None else time.strftime("%Y-%m-%d %H:%M",
                                                                             time.localtime(expires_at)),
                         "permanent": "yes" if self.is_permanently_banned(record["user"]) else "",
                         "note": (record["note"] or "") if notes else ""})

        return rows

    def bans_csv(self, rows):
        import io

        text = io.StringIO()
        writer = csv.DictWriter(text, fieldnames=self.BANS_COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        return text.getvalue()

    def export_bans(self, path, only=None):
        """Saves everyone banned now to a CSV file (user, kind, reason, ban number, ends,
        permanent, note), for a spreadsheet, a backup or to trade. Returns how many."""

        rows = self.bans_rows(only=only)
        temp_path = path + ".tmp"

        with open(temp_path, "w", encoding="utf-8", newline="") as file_handle:
            file_handle.write(self.bans_csv(rows))

        os.replace(temp_path, path)
        return len(rows)

    @staticmethod
    def read_bans_csv(text):
        import io

        reader = csv.DictReader(io.StringIO(text))

        if not reader.fieldnames or "user" not in [name.strip().lower() for name in reader.fieldnames]:
            raise ValueError("this isn't an Anti-Leecher bans file (Export Bans… makes one): it needs a "
                             "\"user\" column")

        # A note line (# …) with commas spills into extra columns (key None): only the named
        # columns count
        return [{key.strip().lower(): (value if isinstance(value, str) else "").strip()
                 for key, value in row.items() if key is not None}
                for row in reader]

    def import_bans(self, path):
        """Bans everyone in a CSV file from Export Bans… (or one you made: only "user" is needed)."""

        if os.path.getsize(path) > self.MAX_IMPORT_SIZE:
            raise ValueError("the file is too large")

        with open(path, encoding="utf-8-sig") as file_handle:
            rows = self.read_bans_csv(file_handle.read())

        return self.take_in_bans(rows, os.path.basename(path))

    def take_in_bans(self, rows, source):
        """Bans the users in rows who aren't banned now. "Add to my bans" keeps everyone else;
        "Replace" unbans everyone not in the file. The Never ban list always wins. A "Trader"
        reason puts them on the Trader List. Returns (banned, skipped)."""

        never = {entry.strip() for entry in self.settings["never_ban"]}
        now = time.time()
        banned = skipped = 0
        permanent = []
        listed = set()

        for row in rows:
            user = str(row.get("user") or "").strip()
            category = "slow" if row.get("kind") == "slow" else "leecher"

            if not user or user.startswith("#"):
                continue        # a note line (# …)

            listed.add(user)
            expires_at = None

            if (row.get("reason") or "").lower().startswith("trader") and \
                    user not in self.get_trader_names() and user not in never:
                self.settings["traders"].append(user)       # kept banned by the Trader List
                self.known_traders.add(user)

            if row.get("ends"):
                try:
                    expires_at = time.mktime(time.strptime(row["ends"], "%Y-%m-%d %H:%M"))
                except ValueError:
                    expires_at = None

            if user in never or self.database.is_active(user, category) or \
                    (expires_at is not None and expires_at <= now):
                skipped += 1
                continue

            reason = row.get("reason") or "Imported"

            try:
                offences = max(1, int(row.get("ban number") or 1))
            except ValueError:
                offences = 1

            if self.settings["ban_leechers"]:
                self.core.network_filter.ban_user(user)

            if self.settings["ignore_leechers"]:
                self.core.network_filter.ignore_user(user)

            if category == "leecher":
                if user not in self.settings["detected_leechers"]:
                    self.settings["detected_leechers"].append(user)

                self.known_leechers.add(user)

            self.database.save(user, category, reason, offences, expires_at)
            self.database.add_event(user, category, "caught", "Imported from %s: %s" % (source, reason))

            if row.get("note"):
                self.database.set_note(user, category, row["note"])

            if row.get("permanent"):
                permanent.append(user)

            banned += 1

        if permanent:
            self.ban_permanently(permanent)

        unbanned = 0

        if self.settings["bans_import_mode"] == "Replace":
            gone = sorted({record["user"] for record in self.database.get_active()
                           if record["user"] not in listed})

            if gone:
                self.unban_users(gone)
                unbanned = len(gone)

        self.log("Bans from %s: banned %d, skipped %d (already banned, ended, or Never ban)%s",
                 (source, banned, skipped, ", unbanned %d not in it (Replace)" % unbanned if unbanned else ""))
        self.refresh_views(force=True)
        return banned, skipped

    EXPORT_KINDS = {None: ("Export Bans", "anti-leecher-bans.csv", "ban"),
                    "permanent": ("Export Permanent Bans", "anti-leecher-permanent-bans.csv", "permanent ban"),
                    "traders": ("Export Traders", "anti-leecher-traders.csv", "trader")}

    def on_export_bans(self, parent, only=None):
        from pynicotine.gtkgui.widgets.filechooser import FileChooserSave

        FileChooserSave(
            **dialog_owner(FileChooserSave, parent),
            callback=lambda selected, _data: self.on_export_bans_selected(selected[0], parent, only),
            title=self.EXPORT_KINDS[only][0], initial_file=self.EXPORT_KINDS[only][1]
        ).present()

    def on_export_bans_selected(self, path, parent, only=None):
        try:
            count = self.export_bans(path, only)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.show_message(parent, "Export Failed", str(error))
            return

        word = self.EXPORT_KINDS[only][2]
        self.log("Exported %d %ss to %s", (count, word, path))
        self.show_message(parent, "Export Done", "Saved %d " + word + "%s to %s.\n\nImport Bans… reads it back, here "
                          "or in another Nicotine+." % (count, "" if count == 1 else "s", path))

    def on_import_bans(self, parent):
        from pynicotine.gtkgui.widgets.filechooser import FileChooser

        FileChooser(
            **dialog_owner(FileChooser, parent),
            callback=lambda selected, _data: self.on_import_bans_selected(selected[0], parent),
            title="Import Bans"
        ).present()

    def on_import_bans_selected(self, path, parent):
        try:
            banned, skipped = self.import_bans(path)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.show_message(parent, "Import Failed", "Couldn't read %s: %s" % (path, error))
            return

        self.show_message(parent, "Imported", "Banned %d user%s.%s" % (
            banned, "" if banned == 1 else "s",
            " Skipped %d: already banned, their ban has ended, or on the Never ban list." % skipped
            if skipped else ""))

    def on_export(self, _button, form, parent):
        from pynicotine.gtkgui.widgets.filechooser import FileChooserSave

        FileChooserSave(
            **dialog_owner(FileChooserSave, parent),
            callback=self.on_export_selected, callback_data=(form, parent),
            title="Export Anti-Leecher Settings", initial_file="anti-leecher-settings.json"
        ).present()

    def on_export_selected(self, selected, data):
        form, parent = data

        path = selected[0]
        database_path = None

        try:
            count = self.export_config(path, form)

            backup = getattr(form, "backup_database", None)

            if backup is not None and backup.get_active() and self.database is not None:
                database_path = os.path.splitext(path)[0] + ".db"
                self.backup_database(database_path)

        except (OSError, ValueError, sqlite3.Error) as error:
            self.show_message(parent, "Export Failed", str(error))
            return

        message = "Saved %d settings to %s" % (count, path)

        if database_path:
            message += "\n\nThe ban database is in %s. To restore it, turn the plugin off, replace %s " \
                       "with it, and turn the plugin on again." % (
                           database_path, os.path.join(config.data_folder_path, self.DATABASE_NAME))

        self.log("Exported %d settings to %s%s", (count, path, " and the database" if database_path else ""))
        self.show_message(parent, "Export Done", message)

    def export_config(self, path, form):
        """Saves every setting as shown, including changes that weren't applied yet.
        Returns how many settings were saved."""

        settings = {}

        for name in form.dialog.option_widgets:
            if name in self.NOT_EXPORTED:
                continue

            value = form.read(name)
            settings[name] = list(dict.fromkeys(value)) if isinstance(value, list) else value

        for name in self.HIDDEN_EXPORTED:
            settings[name] = self.settings[name]

        data = {"format": self.CONFIG_FORMAT, "version": 2, "exported": time.strftime("%Y-%m-%d %H:%M"),
                "settings": settings}
        temp_path = path + ".tmp"

        with open(temp_path, "w", encoding="utf-8") as file_handle:
            json.dump(data, file_handle, indent=2, ensure_ascii=False)
            file_handle.write("\n")

        os.replace(temp_path, path)
        return len(settings)

    def backup_database(self, path):
        """Consistent copy of the database while the plugin keeps using it."""

        temp_path = path + ".tmp"

        if os.path.exists(temp_path):
            os.remove(temp_path)

        target = sqlite3.connect(temp_path)

        try:
            self.database.connection.backup(target)
        finally:
            target.close()

        os.replace(temp_path, path)

    def on_import(self, _button, form, parent):
        from pynicotine.gtkgui.widgets.filechooser import FileChooser

        FileChooser(
            **dialog_owner(FileChooser, parent),
            callback=self.on_import_selected, callback_data=(form, parent),
            title="Import Anti-Leecher Settings"
        ).present()

    def on_import_selected(self, selected, data):
        form, parent = data

        try:
            changed, added = self.import_file(selected[0], form)
        except (OSError, ValueError) as error:
            self.show_message(parent, "Import Failed", "Couldn't read %s: %s" % (selected[0], error))
            return

        if not changed and not added:
            self.show_message(parent, "Nothing to Import", "Your settings already match this file.")
            return

        parts = []

        if changed:
            parts.append("changed %d setting%s" % (changed, "" if changed == 1 else "s"))

        if added:
            parts.append("added %d list entr%s" % (added, "y" if added == 1 else "ies"))

        self.show_message(parent, "Imported", "%s.\n\nLook through the pages, then click Apply to keep them."
                          % " and ".join(parts).capitalize())

    def import_file(self, path, form):
        """Shows the file's settings in the form. Lists only get the entries they're missing,
        nothing is removed, and nothing is saved until the user clicks Apply.
        Returns (settings changed, list entries added)."""

        if os.path.getsize(path) > self.MAX_IMPORT_SIZE:
            raise ValueError("the file is too large")

        with open(path, encoding="utf-8") as file_handle:
            data = json.load(file_handle)

        if not isinstance(data, dict):
            raise ValueError("this isn't an Anti-Leecher settings file")

        if data.get("format") == self.EXPORT_FORMAT:
            # Older export with only the lists
            settings = {name: data.get(name, []) for name, _label in self.EXPORTED_LISTS}

        elif data.get("format") == self.CONFIG_FORMAT and isinstance(data.get("settings"), dict):
            settings = data["settings"]

        else:
            raise ValueError("this isn't an Anti-Leecher settings file")

        changed = added = 0

        for name, value in settings.items():
            if name in self.NOT_EXPORTED:
                continue

            if name in self.HIDDEN_EXPORTED:
                if value != self.settings[name] and type(value) is type(self.settings[name]):
                    self.settings[name] = value
                continue

            widget = form.dialog.option_widgets.get(name)

            if widget is None:
                # From another version of the plugin
                continue

            current = form.read(name)

            if isinstance(current, list):
                if not isinstance(value, list):
                    raise ValueError("'%s' isn't a list" % name)

                added += self.add_list_entries(widget, current, value)

            elif value != current and self.set_option(widget, current, value):
                changed += 1

        return changed, added

    @staticmethod
    def add_list_entries(treeview, current, entries):
        shown = set(current)
        added = 0

        for entry in entries:
            if not isinstance(entry, str):
                continue

            entry = entry.strip()[:500]

            if entry and entry not in shown:
                shown.add(entry)
                treeview.row_id += 1
                treeview.add_row([entry, treeview.row_id], select_row=False)
                added += 1

        return added

    @staticmethod
    def set_option(widget, current, value):
        """Show a value in an option widget, if it has the same type as the current one."""

        from pynicotine.gtkgui.dialogs.preferences import Preferences
        from pynicotine.gtkgui.widgets.textview import TextView

        if isinstance(current, bool):
            if not isinstance(value, bool):
                return False

        elif isinstance(current, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return False

        elif isinstance(current, str):
            if not isinstance(value, str):
                return False

            if isinstance(widget, TextView):
                # Preferences.set_widget unescapes text, so set it as it is
                widget.set_text(value)
                return True

        else:
            return False

        Preferences.set_widget(widget, value)
        return True

    def refresh_views(self, force=False):
        """Update the lists of detected users that are on screen."""

        for view in (self.dialog_form, self.main_tab):
            if view is not None:
                # Only the display: a problem here mustn't stop a ban (or keep its window open)
                try:
                    view.refresh(force)
                except Exception as error:
                    self.log("Couldn't update the lists on screen: %s", error)

    # Chat commands #

    COMMAND_HELP = (
        ('status', 'bans, IP blocks and what it caught lately'),
        ('ips', 'the IP blocks'),
        ('why <user>', 'why a user was caught'),
        ('recheck <user>', 'check their shares again'),
        ('leech <user>', 'ban as a leecher'),
        ('ban <user>', 'ban permanently'),
        ('unban <user>', 'lift a ban'),
        ('never <user>', 'never ban them'),
    )

    def al_command(self, args, user=None, room=None):
        if suite_command(self, "al", args, self.COMMAND_HELP, status=False):
            return

        """/al status, /al why <user>, /al recheck <user>, /al leech <user>, /al ban <user>, /al unban <user>,
        /al never <user>. In a private
        chat, the user defaults to the person you're chatting with."""

        action, _separator, target = args.strip().partition(" ")
        target = target.strip() or user

        if self.database is None:
            return False

        if action == "status":
            self.output(self.format_status())
            return True

        if action == "ips":
            for line in self.describe_ip_blocks(args.strip().partition(" ")[2]):
                self.output(line)
            return True

        if not target:
            self.output("Usage: /al %s <user>" % action)
            return False

        if action == "why":
            for line in self.describe_user(target):
                self.output(line)
            return True

        if action == "recheck":
            if not self.share_list_hooked:
                self.output("Rechecking needs Anti-Leecher to read share lists, which isn't available.")
                return False

            self.recheck_users([target])
            self.output("Rechecking %s. The result appears in the log." % target)
            return True

        if action == "leech":
            description = self.ban_as_leecher(target)

            if description is None:
                self.output("%s is already banned as a leecher." % target)
                return True

            self.output("Banned %s as a leecher, %s. Use /al unban %s to lift it." % (target, description, target))
            return True

        if action == "ban":
            if self.is_permanently_banned(target):
                self.output("%s is already banned permanently." % target)
                return True

            was_never_ban = self.is_never_ban(target)
            self.ban_permanently([target])
            self.output("Banned %s permanently%s. Use /al unban %s to lift it." % (
                target, " and removed them from the never ban list" if was_never_ban else "", target))
            return True

        if action == "unban":
            if not self.is_banned_by_plugin(target) and target not in self.settings["detected_leechers"]:
                self.output("%s isn't banned by Anti-Leecher." % target)
                return False

            self.unban_users([target], self.settings["never_ban_removed"])
            self.output("Unbanned %s." % target)
            return True

        if action == "never":
            if not self.add_never_ban([target]):
                self.output("%s is already on the never ban list." % target)
                return True

            self.output("Added %s to the never ban list. They won't be checked or banned." % target)
            return True

        return False

    def ip_blocks(self):
        """[(ip, user)] of Nicotine+'s IP block list (Preferences → Ban List)."""
        blocked = self.config.sections.get("server", {}).get("ipblocklist") or {}
        return sorted(((ip, user or "") for ip, user in blocked.items()), key=lambda item: item[1].lower())

    def describe_ip_blocks(self, words=""):
        """/al ips [text]: each blocked IP, who it was, and whether Anti-Leecher banned them
        (why, and until when). Ones whose ban has ended but stay blocked are marked ⚠️."""

        wanted = str(words or "").lower().split()
        rows = self.ip_block_rows(words)

        if not rows:
            return ["No IP blocks%s." % (" match \"%s\"" % words.strip() if wanted else "")]

        lines = [self.ip_blocks_summary(rows, bool(wanted)) +
                 " Lift one in Preferences → Ban List, or /al unban <user>."]
        lines += ["%s  %s  %s" % (row["ip"], row["user"] or "(no user)", row["status"]) for row in rows]
        return lines

    def ip_block_rows(self, words=""):
        """[{"ip", "user", "kind" ("active", "ended" or "yours"), "status"}], only those with
        every word typed."""

        wanted = str(words or "").lower().split()
        rows = []

        for ip, user in self.ip_blocks():
            if wanted and not all(word in ("%s %s" % (ip, user)).lower() for word in wanted):
                continue

            records = self.database.connection.execute(
                "SELECT * FROM bans WHERE user = ? ORDER BY active DESC", (user,)).fetchall() if user else []
            active = [record for record in records if record["active"]]

            if active:
                record = active[0]
                until = "forever" if not record["expires_at"] else "until " + self.format_time(record["expires_at"])
                kind, status = "active", "🚫 %s: %s, %s" % (record["category"], record["reason"], until)
            elif records:
                kind, status = "ended", "⚠️ Anti-Leecher's ban has ended, but the IP is still blocked"
            else:
                kind, status = "yours", "blocked by you (not Anti-Leecher)"

            rows.append({"ip": ip, "user": user, "kind": kind, "status": status})

        return rows

    @staticmethod
    def ip_blocks_summary(rows, matching=False):
        return "IP blocks: %d%s · %d by Anti-Leecher · %d ended but still blocked (⚠️)." % (
            len(rows), " matching" if matching else "", sum(1 for row in rows if row["kind"] != "yours"),
            sum(1 for row in rows if row["kind"] == "ended"))

    def status_lines(self):
        """For Telegram Notify's /status."""

        if self.database is None:
            return []

        records = self.database.get_active()
        return ["🛡 Anti-Leecher: %d banned now" % len(records)]

    def format_status(self):
        records = self.database.get_active()
        timed = len(self.filter_bans(records, "timed"))
        return "Anti-Leecher: %d banned now (%d with a timer, %d permanent). %s" % (
            len(records), timed, len(records) - timed, self.format_statistics())

    def describe_user(self, user):
        records = [record for record in self.database.get_history() if record["user"] == user]
        lines = []

        if self.is_never_ban(user):
            lines.append("%s is on the never ban list." % user)

        if not records:
            return lines or ["%s isn't in the Anti-Leecher database." % user]

        for record in records:
            kind = "slow user" if record["category"] == "slow" else "leecher"
            line = "%s, %s: %s. Caught %s" % (user, kind, record["reason"],
                                              "once" if record["times"] <= 1 else "%d times" % record["times"])

            if record["last_caught"]:
                line += ", last %s" % self.format_time(record["last_caught"])

            if record["active"] and self.is_punished(user):
                line += ". " + self.format_ban_status(record)
            elif record["unbanned_at"]:
                line += ". Unbanned %s (%s)" % (self.format_time(record["unbanned_at"]), record["unban_reason"])
            else:
                line += ". Not banned"

            lines.append(line + ".")

        size = self.database.get_share_sizes([user]).get(user)

        if size is not None:
            line = "Shares %s in %d files / %d folders" % (
                self.format_size(size["size"]), size["files"], size["folders"])

            if size["private_files"] or size["private_folders"]:
                line += ", plus %d files / %d folders private" % (size["private_files"], size["private_folders"])

            lines.append("%s (seen %s)." % (line, self.format_time(size["time"])))

        if self.settings["save_requests"]:
            paths = self.database.get_requests([user]).get(user, [])

            if paths:
                lines.append("Wanted: %s" % ", ".join(self.short_path(path) for path in paths[:5])
                             + (" (+%d more)" % (len(paths) - 5) if len(paths) > 5 else ""))

        return lines

    # Main window tab #

    def update_main_tab(self):
        """Add or remove the tab, depending on the setting. Nicotine+ has no official way to
        add one, so everything else keeps working if an update makes this fail."""

        if not self.settings["main_tab"]:
            self.remove_main_tab()
            self.tab_failed = False
            return

        # Not loaded in headless mode
        module = sys.modules.get("pynicotine.gtkgui.application")

        if module is None or self.main_tab is not None or self.tab_failed:
            return

        tab = None

        try:
            application = next(
                (owner for callbacks in events._callbacks.values()  # pylint: disable=protected-access
                 for owner in (getattr(callback, "__self__", None) for callback in callbacks)
                 if isinstance(owner, module.Application)), None
            )

            if application is None or application.window is None:
                return

            tab = MainTab(self, application)
            tab.install()
            self.main_tab = tab
        except Exception as error:
            self.tab_failed = True
            self.log("Couldn't add the Anti-Leecher tab to the main window: %s", error)

            if tab is not None:
                self.main_tab = tab
                self.remove_main_tab()

    def remove_main_tab(self):
        tab, self.main_tab = self.main_tab, None

        if tab is None:
            return

        try:
            tab.remove()
        except Exception as error:
            self.log("Couldn't remove the Anti-Leecher tab from the main window: %s", error)

    def build_settings_menu(self, form, parent, menu_pages, scrolled=False):
        """Arrange the options of a settings dialog into pages, with a side menu."""

        from gi.repository import Gtk

        dialog = form.dialog
        container = dialog.primary_container
        rows = list(container)
        names = [name for name, data in dialog_options(dialog).items() if data.get("type")]

        # Nicotine+ 3.4 puts the rows in a box per option group (one, as ours have no group)
        if len(rows) == 1 and len(names) > 1 and len(list(rows[0])) == len(names):
            dialog.primary_container.remove(rows[0])
            container = rows[0]
            rows = list(container)

        if len(rows) != len(names):
            raise RuntimeError("unexpected dialog layout")

        widgets = dict(zip(names, rows))
        listed = {name for _title, page_names in menu_pages for name in page_names} | set(self.HIDDEN_OPTIONS)
        # Options a page list forgot, so they can't go missing
        pages = [*menu_pages, ("Unsorted", [name for name in names if name not in listed])]

        # Not shown, but still read and saved through the dialog
        form.hidden_rows = [widgets[name] for name in self.HIDDEN_OPTIONS if name in widgets]

        stack = Gtk.Stack(hexpand=True, vexpand=True, vhomogeneous=False, visible=True)
        sidebar = Gtk.StackSidebar(stack=stack, visible=True)
        layout = Gtk.Box(spacing=18, visible=True)

        for row in rows:
            container.remove(row)

        advanced_pages = []

        for title, page_names in pages:
            page_rows = [widgets[name] for name in page_names if name in widgets]

            if not page_rows and title not in self.LIST_PAGES:
                continue

            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=True)

            application = dialog.application

            if title == self.LIST_PAGE:
                form.view = BanListView(self, parent, application)
                add(page, form.view.widget)

                # The rest of the ⋯ More menu: they also stay on their own pages
                for label, callback in (
                        ("Export Bans…", lambda: self.on_export_bans(parent)),
                        ("Export Permanent Bans…", lambda: self.on_export_bans(parent, "permanent")),
                        ("Import Bans…", lambda: self.on_import_bans(parent)),
                        ("Export Settings…", lambda: self.on_export(None, form, parent)),
                        ("Import Settings…", lambda: self.on_import(None, form, parent)),
                        ("Reset Statistics…", lambda: form.stats.on_reset(None) if form.stats else None),
                        ("Reset Settings to Defaults…", lambda: self.on_reset_defaults(None, form, parent))):
                    form.view.add_more_item(label, callback)

            elif title == self.HISTORY_PAGE:
                form.history = HistoryView(self, parent, application)
                add(page, form.history.widget)

            elif title == self.STATS_PAGE:
                form.stats = StatsView(self, parent)
                add(page, form.stats.widget)

            elif title == self.IP_PAGE:
                form.ip_blocks = IpBlocksView(self, parent, application)
                add(page, form.ip_blocks.widget)

            elif title == self.TRADERS_PAGE:
                form.traders = TradersView(self, parent)
                add(page, form.traders.widget)


            for name in page_names:
                if name not in widgets:
                    continue

                if name in self.SETTINGS_HEADINGS:
                    heading = Gtk.Label(label=self.SETTINGS_HEADINGS[name], xalign=0, margin_top=12,
                                        visible=True)
                    heading.get_style_context().add_class("heading")
                    add(page, heading)

                add(page, widgets[name])
                mark = self.changed_mark(form, name)

                if mark is not None:
                    add(page, mark)

                if name in self.SETTINGS_NOTES:
                    note = Gtk.Label(label=self.SETTINGS_NOTES[name], xalign=0, wrap=True, margin_end=12,
                                     visible=True)
                    note.get_style_context().add_class("dim-label")
                    add(page, note)

                if name == "free_folders":
                    self.build_free_folders_row(form, parent, page)

            if title == self.BACKUP_PAGE:
                self.build_backup_row(form, parent, page)

            if title == self.FIRST_SETTINGS_PAGE:
                self.build_reset_row(form, parent, page)

            stack.add_titled(page, title, title)

            if title in self.ADVANCED_PAGES:
                advanced_pages.append(page)

        self.link_share_check_options(form, widgets)
        self.link_sus_options(form, widgets)
        self.link_ban_length_options(form, widgets)
        sidebar = self.build_advanced_switch(form, stack, sidebar, advanced_pages)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, vexpand=True, visible=True)
        if not scrolled:
            # Full size only in the settings window: in the main window's tab it would
            # resize Nicotine+ itself
            try:
                add(content, settings_window_buttons(dialog))
            except Exception:
                pass

        add(content, self.build_settings_check(form))
        page_area = stack

        if scrolled:
            # The settings dialog scrolls by itself
            page_area = Gtk.ScrolledWindow(
                child=stack, hexpand=True, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, visible=True)
            stack.connect("notify::visible-child", lambda *_args: page_area.get_vadjustment().set_value(0))

        add(content, page_area)

        add(layout, sidebar)    # side menu and the advanced switch
        add(layout, content)
        form.layout = layout
        form.stack = stack

    def build_advanced_switch(self, form, stack, sidebar, advanced_pages):
        """Side menu with an "Advanced settings" switch below it. Returns the new side menu column."""

        from gi.repository import Gtk

        # Not stretched: the label below expands, which would otherwise widen the whole side menu
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=False, visible=True)
        sidebar.set_vexpand(True)
        # Lined up with the text of the side menu entries
        row = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=15, margin_end=12, visible=True)
        label = Gtk.Label(label="Advanced", xalign=0, hexpand=True, visible=True)
        switch = Gtk.Switch(active=self.settings["show_advanced"], valign=Gtk.Align.CENTER, visible=True)
        row.set_tooltip_text("Advanced settings: show every option. The basic pages are enough for most people.")

        add(row, label)
        add(row, switch)
        add(column, sidebar)
        add(column, row)

        def update(*_args):
            show = switch.get_active()
            self.settings["show_advanced"] = show

            # Hidden pages are left out of the side menu. In GTK 4 the side menu follows the
            # stack page's own visibility, in GTK 3 the child's.
            for page in advanced_pages:
                page.set_visible(show)

                if hasattr(stack, "get_page"):
                    stack.get_page(page).set_visible(show)

            current = stack.get_visible_child()

            if current is None or not current.get_visible():
                stack.set_visible_child_name(self.FIRST_SETTINGS_PAGE)

        switch.connect("notify::active", update)
        update()
        form.advanced_switch = switch
        return column

    def link_ban_length_options(self, form, rows):
        """The ban timer options only matter with the timer on, the unit only with a length
        above 0, and the repeat bans only with longer bans for repeat leechers on."""

        option_widgets = form.dialog.option_widgets
        switch = option_widgets.get("leech_unban")
        entry = option_widgets.get("leech_unban_time")
        escalate = option_widgets.get("leech_escalate")
        names = ("leech_unban_time", "leech_unban_unit", "leech_escalate", "leech_repeat_lengths")

        if switch is None or entry is None or escalate is None or any(name not in rows for name in names):
            return

        def update(*_args):
            timer = switch.get_active()
            rows["leech_unban_time"].set_sensitive(timer)
            rows["leech_unban_unit"].set_sensitive(timer and self._to_float(entry.get_text()) > 0)
            rows["leech_escalate"].set_sensitive(timer)
            rows["leech_repeat_lengths"].set_sensitive(timer and escalate.get_active())

        switch.connect("notify::active", update)
        entry.connect("changed", update)
        escalate.connect("notify::active", update)
        update()

    def link_sus_options(self, form, rows):
        """The suspicious patterns only work while the detector is on."""

        option_widgets = form.dialog.option_widgets
        switch = option_widgets.get("enable_sus_detector")
        dependants = [name for name in ("sus_pattern_1000_50", "sus_divisible_by_25", "sus_more_folders_than_files",
                                        "sus_custom_patterns", "sus_double_check") if name in rows]

        if switch is None:
            return

        def update(*_args):
            for name in dependants:
                rows[name].set_sensitive(switch.get_active())

        switch.connect("notify::active", update)
        update()

    def link_share_check_options(self, form, rows):
        """Grey out whichever of checking every new user and the size band isn't in use."""

        option_widgets = form.dialog.option_widgets
        switch = option_widgets.get("check_all_users")
        spins = [option_widgets.get(name) for name in self.SIZE_BAND_OPTIONS]

        if switch is None or None in spins or "check_all_users" not in rows:
            return

        def update(*_args):
            check_all = switch.get_active()
            band = any(spin.get_value_as_int() > 0 for spin in spins)

            # If both are set, checking every new user wins, like in check_user
            rows["check_all_users"].set_sensitive(check_all or not band)

            for name in self.SIZE_BAND_OPTIONS:
                rows[name].set_sensitive(not check_all)

        switch.connect("notify::active", update)

        for spin in spins:
            spin.connect("value-changed", update)

        update()

    def tick(self):
        # Nicotine+ may still run a tick that was already queued when the plugin was turned off
        if self.timer_id is None:
            return

        try:
            self.install_settings_menu()
            self.update_main_tab()
            self.sync_detected_leechers()
            self.process_never_ban()
            self.process_permanent_bans()
            self.process_traders()
            self.process_leech_unbans()
            self.process_size_checks()
            self.refresh_views()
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

        if removed:
            self.remove_permanent_bans(removed)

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

    def punish(self, user, reason, details, timed=False, count_in_stats=True, offences=None):
        actions = []

        if count_in_stats:
            files, folders = self.last_counts.get(user, (0, 0))
            self.record_outcome(user, self.classify_ban(user, reason), files, folders)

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

        if offences is None:
            record = self.database.get(user, "leecher")
            offences = (record["offences"] if record is not None else 0) + 1

        ban_seconds = self.get_leech_ban_seconds(offences) if timed else None
        expires_at = None if ban_seconds is None else time.time() + ban_seconds

        self.database.save(user, "leecher", details, offences, expires_at)
        self.database.add_event(user, "leecher", "caught", details)
        self.save_requests(user)

        if offences > 1:
            actions.append("%s ban" % self.ordinal(offences))

        if ban_seconds is not None:
            actions.append("expires in %s" % self.format_duration(ban_seconds))

        self.log("%s: %s. Action: %s.", (reason, user, ", ".join(actions) or "logged only"))

    def reason_kind(self, record):
        """Which Reason filter a ban record belongs to, from its saved reason."""

        reason = record["reason"] or ""

        if record["category"] == "slow":
            return "slow"
        if reason.startswith("Bot"):
            return "bot"
        if reason.startswith("Suspicious"):
            return "suspicious"
        if reason.startswith("Spoofed"):
            return "spoofed"
        if reason.startswith(self.DOWNLOADS_REASONS):
            return "folders"
        if "by hand" in reason.lower():
            return "hand"
        if "share list didn't arrive" in reason:
            return "no_list"
        if " private" in reason:
            return "private"
        return "leecher"

    def classify_ban(self, user, reason):
        """The result shown in the statistics for a ban with this reason."""

        if reason.startswith("Recheck: "):
            reason = reason[len("Recheck: "):]

        if reason.startswith("Bot"):
            return "bot"

        if reason.startswith("Spoofed"):
            return "spoofed"

        if reason.startswith("Suspicious"):
            return "suspicious"

        private_files = self.private_counts.get(user, (0, 0))[0]
        public_files = self.last_counts.get(user, (0, 0))[0]
        return "private" if private_files > public_files else "leecher"

    def log_routine(self, message, args=None):
        """Log lines about users who pass and checks under way, left out with the quiet log on.
        Bans, unbans, warnings and errors are always logged."""

        if not self.settings["quiet_log"]:
            self.log(message, args)

    def record_outcome(self, user, outcome, num_files, num_folders):
        if not self.settings["record_stats"] or self.database is None:
            return

        try:
            self.database.save_outcome(user, outcome, num_files, num_folders)
        except sqlite3.Error as error:
            self.log("Couldn't save statistics: %s", error)

    def accept(self, user, num_files, num_folders, is_buddy=False, message=None):
        """message replaces the usual log line, or "" for none."""
        self.recent_requests.pop(user, None)
        was_detected = user in self.settings["detected_leechers"]

        if was_detected:
            self.settings["detected_leechers"].remove(user)

        # Removed by the plugin itself, not by hand
        self.known_leechers.discard(user)

        self.probed_users[user] = "okay"
        self.pattern_flagged.pop(user, None)

        if not is_buddy:
            self.record_outcome(user, "sharer", num_files, num_folders)

        if message is not None:
            if message:
                self.log_routine(message)
        elif is_buddy:
            self.log_routine("Buddy %s is sharing %d files in %d folders. Not complaining.",
                     (user, num_files, num_folders))
        else:
            self.log_routine("User %s meets requirements (%d files, %d folders).", (user, num_files, num_folders))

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
        self.database.add_event(user, "leecher", "unbanned", reason)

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

    def check_user(self, user, num_files, num_folders, source="server", shared_size=None):
        num_files = num_files or 0
        num_folders = num_folders or 0
        state = self.probed_users.get(user)

        if state is not None and state != "okay":
            self.last_counts[user] = (num_files, num_folders)

        if source == "peer":
            # Their share list arrived, so a pending size check is answered
            self.size_checks.pop(user, None)

        if state is None or state == "okay":
            # Not watching this user, or already accepted
            return

        if self.is_never_ban(user):
            self.probed_users.pop(user, None)
            return

        if self.is_permanently_banned(user):
            # Banned by hand, so sharing enough doesn't unban them
            self.probed_users[user] = "processed_leecher"
            return

        if state in ("requesting_shares", "requesting_verify") and source != "peer":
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
                if self.settings["sus_double_check"] and source != "peer":
                    # The server's numbers can be out of date. Their real share list decides:
                    # still suspicious and they're banned, otherwise the normal checks apply.
                    self.start_size_check(user, num_files, num_folders, "suspicious")
                    return

                self.pattern_flagged[user] = (num_files, num_folders, time.monotonic())
                counts = "%d files / %d folders" % (num_files, num_folders)
                self.punish(user, "Suspicious share pattern (%s)" % counts, "Suspicious pattern: %s" % counts)
            return

        if num_files >= self.settings["num_files"] and num_folders >= self.settings["num_folders"]:
            if state == "processed_leecher" and source != "peer":
                # Banned, and the server now shows enough. Its numbers include locked (private)
                # files and can be spoofed, so only their share list can show they now share
                # enough publicly. It decides when it arrives.
                self.start_reform_check(user, num_files, num_folders)
                return

            if (source != "peer" and self.settings["check_all_users"] and self.share_list_hooked
                    and state.startswith("requesting")):
                # Let them download now and check their share list meanwhile. The size
                # band is checked then too, once the size is known.
                # start_size_check logs that they're allowed while being checked
                self.accept(user, num_files, num_folders, message="")
                self.start_size_check(user, num_files, num_folders, "verify")
                return

            if self.in_size_band(num_files, num_folders) and not self.passes_size_band(
                    user, state, num_files, num_folders, shared_size):
                return

            message = None

            if source == "peer" and shared_size is not None:
                # The result of a share list check, not a new check
                message = "Share list of %s checked: %s (%s). Passes." % (
                    user, self.describe_counts(user, num_files, num_folders), self.format_size(shared_size))

            self.accept(user, num_files, num_folders, message=message)
            return

        if not state.startswith("requesting"):
            # Already dealt with this session
            return

        if user in self.settings["detected_leechers"]:
            # Already dealt with in a previous session
            self.probed_users[user] = "processed_leecher"
            return

        if (num_files <= 0 or num_folders <= 0) and state != "requesting_shares" and source != "peer":
            # SoulseekQt only sends its share counts to the server on startup,
            # so verify the real numbers with the peer
            self.log_routine("User %s shows 0 shares; requesting share list to verify…", user)
            self.probed_users[user] = "requesting_shares"
            self.core.userbrowse.request_user_shares(user)
            return

        counts = self.describe_counts(user, num_files, num_folders)

        if self.settings["size_check"]:
            if shared_size is None:
                # Find out how much they share before deciding
                self.start_size_check(user, num_files, num_folders)
                return

            min_gb = self.settings["size_min_gb"]

            if min_gb > 0 and shared_size >= min_gb * self.SIZE_UNITS["gb"]:
                self.probed_users[user] = "okay"
                self.log("User %s has only %s, but shares %s (at least %d GB). Not banning.",
                         (user, counts, self.format_size(shared_size), min_gb))
                return

            # The size is shown from the share sizes table, so not saved in the reason
            self.punish(user, "Leecher detected (%s, sharing %s)" % (counts, self.format_size(shared_size)), counts,
                        timed=True)
            return

        self.punish(user, "Leecher detected (%s)" % counts, counts, timed=True)

    # Share list check #

    def on_share_list(self, msg):
        user = msg.username

        if self.database is None or not user:
            return

        public, private = share_list_folders(msg)
        public_files = sum(len(files) for _folder_path, files in public)
        public_size = sum(file_size(entry) for _folder_path, files in public for entry in files)
        private_folders = len(private)
        private_files = sum(len(files) for _folder_path, files in private)
        downloads = None

        if self.settings["ban_downloads_only"]:
            fraction, name = downloads_share(public, self.settings["downloads_folder_names"])

            if fraction * 100 >= self.settings["downloads_only_percent"]:
                downloads = (fraction, name)

        try:
            self.check_share_list(user, public_files, len(public), public_size, private_files, private_folders,
                                  downloads)
        except Exception as error:
            self.log("Couldn't check the share list of %s: %s", (user, error))

    def check_share_list(self, user, public_files, public_folders, public_size, private_files, private_folders,
                         downloads=None):
        """downloads: (fraction, entry) if their public files are mostly in the blocked folders."""
        pending = self.size_checks.get(user)
        self.record_share_size(user, public_size, public_files, public_folders, private_files, private_folders)

        if pending is not None and pending[3] == "recheck":
            del self.size_checks[user]
            self.private_counts[user] = (private_files, private_folders)

            try:
                self.finish_recheck(user, public_files, public_folders, public_size, downloads)
            finally:
                self.private_counts.pop(user, None)
            return

        if pending is not None and self.is_spoofing(user, pending, public_files + private_files,
                                                    public_folders + private_folders):
            return

        self.private_counts[user] = (private_files, private_folders)

        if downloads is not None and self.is_downloads_only(user, public_files, public_folders, downloads):
            self.private_counts.pop(user, None)
            return

        try:
            # Only the public part counts
            self.check_user(user, public_files, public_folders, source="peer", shared_size=public_size)
        finally:
            self.private_counts.pop(user, None)

    def describe_downloads(self, num_files, num_folders, downloads):
        fraction, entry = downloads
        return "%d files / %d folders, %d%% in %s" % (num_files, num_folders, round(fraction * 100), entry)

    def is_downloads_only(self, user, num_files, num_folders, downloads):
        """True if their public files are mostly in the blocked folders. Bans them, unless they were banned
        already (then they stay banned). Only for users being checked, not ones you browse."""

        state = self.probed_users.get(user)

        if (state in (None, "okay") or self.is_never_ban(user) or self.is_permanently_banned(user)
                or user in self.core.buddies.users):
            return False

        self.size_checks.pop(user, None)
        self.last_counts[user] = (num_files, num_folders)
        details = self.describe_downloads(num_files, num_folders, downloads)

        if state == "processed_leecher":
            self.log_routine("Share list of %s: %s. Still the blocked folder structure, so they stay banned.",
                             (user, details))
        else:
            self.punish(user, "Blocked folder structure (%s)" % details,
                        self.DOWNLOADS_REASON + details, timed=True)

        return True

    def is_spoofing(self, user, pending, real_files, real_folders):
        """True if the server shows far more than their share list has. Bans them, unless
        they were banned already."""

        percent = self.settings["spoof_percent"]
        _started, server_files, server_folders, _kind = pending

        if percent <= 0 or not (
                real_files * 100 < server_files * percent or real_folders * 100 < server_folders * percent):
            return False

        if (self.is_never_ban(user) or self.is_permanently_banned(user) or user in self.core.buddies.users
                or self.probed_users.get(user) in (None, "okay")):
            return False

        self.size_checks.pop(user, None)
        self.last_counts[user] = (server_files, server_folders)

        if self.probed_users.get(user) != "processed_leecher":
            self.punish(user, "Spoofed share counts (server shows %d files / %d folders, share list has %d / %d)"
                        % (server_files, server_folders, real_files, real_folders),
                        "Spoofed: shows %d files / %d folders, has %d / %d"
                        % (server_files, server_folders, real_files, real_folders), timed=True)

        return True

    def recheck_users(self, users):
        """Download their share lists and judge them by the current rules, like a new request."""

        for user in dict.fromkeys(users):
            self.size_checks[user] = (time.monotonic(), 0, 0, "recheck")
            self.log_routine("Rechecking %s…", user)
            self.core.userbrowse.request_user_shares(user)

    def judge_shares(self, user, num_files, num_folders, shared_size, downloads=None):
        """None if the share list passes the current rules, otherwise (log reason, saved reason)."""

        counts = self.describe_counts(user, num_files, num_folders)

        if downloads is not None:
            details = self.describe_downloads(num_files, num_folders, downloads)
            return "Blocked folder structure (%s)" % details, self.DOWNLOADS_REASON + details

        if self.is_sus_counts(num_files, num_folders):
            return "Suspicious share pattern (%s)" % counts, "Suspicious pattern: %s" % counts

        if num_files < self.settings["num_files"] or num_folders < self.settings["num_folders"]:
            return "Leecher detected (%s, sharing %s)" % (counts, self.format_size(shared_size)), counts

        if self.in_size_band(num_files, num_folders) and \
                shared_size < self.settings["size_min_gb"] * self.SIZE_UNITS["gb"]:
            return ("Shares too little (%s, sharing %s, under %d GB)" % (
                counts, self.format_size(shared_size), self.settings["size_min_gb"]),
                "%s · under %d GB" % (counts, self.settings["size_min_gb"]))

        return None

    def finish_recheck(self, user, num_files, num_folders, shared_size, downloads=None):
        self.last_counts[user] = (num_files, num_folders)
        verdict = self.judge_shares(user, num_files, num_folders, shared_size, downloads)
        summary = "%s (%s)" % (self.describe_counts(user, num_files, num_folders), self.format_size(shared_size))
        banned = self.database.is_active(user, "leecher")

        if self.is_never_ban(user) or user in self.core.buddies.users:
            self.log("Recheck of %s: %s, %s. On the never ban list or a buddy, so nothing changes.",
                     (user, summary, "fails" if verdict else "passes"))

        elif self.is_permanently_banned(user):
            self.log("Recheck of %s: %s, %s. Banned permanently by hand, so they stay banned.",
                     (user, summary, "fails" if verdict else "passes"))

        elif verdict is None:
            if banned:
                self.known_leechers.discard(user)

                if user in self.settings["detected_leechers"]:
                    self.settings["detected_leechers"].remove(user)

                self.forgive(user)
                self.undo_punishment(user, "Passed a recheck")

            self.probed_users[user] = "okay"
            self.log("Recheck of %s: %s, passes%s.", (user, summary, ". Unbanned" if banned else ""))

        elif banned:
            self.log("Recheck of %s: %s, still fails. They stay banned.", (user, summary))

        else:
            self.punish(user, "Recheck: " + verdict[0], verdict[1], timed=True)

        self.refresh_views(force=True)

    def describe_counts(self, user, num_files, num_folders):
        """e.g. "40 files / 2 folders", plus the locked folders while checking a share list."""

        counts = "%d files / %d folders" % (num_files, num_folders)
        private_files, private_folders = self.private_counts.get(user, (0, 0))

        if private_files or private_folders:
            counts += " public, %d files / %d folders private" % (private_files, private_folders)

        return counts

    # Share size check #

    def in_size_band(self, num_files, num_folders):
        """True for users who meet the minimums, but not the higher numbers that are
        trusted without looking at the size. Needs a minimum GB to compare with."""

        if self.settings["size_min_gb"] <= 0 or self.settings["check_all_users"]:
            # Nothing to compare with, or every new user is checked instead
            return False

        upto_files = self.settings["size_check_upto_files"]
        upto_folders = self.settings["size_check_upto_folders"]

        return ((upto_files > 0 and num_files < upto_files)
                or (upto_folders > 0 and num_folders < upto_folders))

    def passes_size_band(self, user, state, num_files, num_folders, shared_size):
        """For users in the size band. Returns True to accept them; otherwise their share
        list was requested, or they were banned for sharing too little."""

        min_bytes = self.settings["size_min_gb"] * self.SIZE_UNITS["gb"]
        counts = self.describe_counts(user, num_files, num_folders)

        if shared_size is None:
            if state.startswith("requesting"):
                # A new request: look at their share list before deciding
                self.start_size_check(user, num_files, num_folders, "band")
                return False

            # Updated stats of a user dealt with earlier: go by what is known
            known = self.database.get_share_sizes([user]).get(user)
            shared_size = known["size"] if known is not None else None

        if shared_size is None or shared_size >= min_bytes:
            return True

        if state != "processed_leecher":
            self.punish(user, "Shares too little (%s, sharing %s, under %d GB)" % (
                counts, self.format_size(shared_size), self.settings["size_min_gb"]),
                "%s · under %d GB" % (counts, self.settings["size_min_gb"]), timed=True)

        return False

    def record_share_size(self, user, size, files, folders, private_files=0, private_folders=0):
        """Remember the size of users this plugin deals with, including when you browse them."""

        if self.database is None:
            return

        if (user in self.size_checks or self.database.get(user, "leecher") is not None
                or self.database.get(user, "slow") is not None):
            self.database.save_share_size(user, size, files, folders, private_files, private_folders)

    def start_size_check(self, user, num_files, num_folders, kind="low"):
        self.size_checks[user] = (time.monotonic(), num_files, num_folders, kind)
        self.probed_users[user] = "requesting_verify" if kind == "verify" else "requesting_shares"

        if kind == "verify":
            self.log_routine("User %s meets the minimums (%d files / %d folders), so they can download. Checking "
                     "their share list meanwhile…", (user, num_files, num_folders))
        elif kind == "suspicious":
            self.log_routine("User %s has a suspicious share pattern (%d files / %d folders); double checking their "
                     "share list before deciding…", (user, num_files, num_folders))
        else:
            self.log_routine("User %s has %d files / %d folders; checking how much they share before deciding…",
                     (user, num_files, num_folders))
        self.core.userbrowse.request_user_shares(user)

    def start_reform_check(self, user, num_files, num_folders):
        """Download a banned user's share list to see if they now share enough. They stay
        banned meanwhile, and if it doesn't arrive."""

        if user in self.size_checks:
            # Already waiting for it
            return

        self.size_checks[user] = (time.monotonic(), num_files, num_folders, "reform")
        self.log_routine("Banned user %s now shows %d files / %d folders; checking their share list before "
                         "unbanning…", (user, num_files, num_folders))
        self.core.userbrowse.request_user_shares(user)

    def process_size_checks(self):
        """Ban users whose share list didn't arrive in time, e.g. offline or firewalled."""

        if not self.size_checks:
            return

        timeout = max(self.settings["size_check_timeout"], 10)
        now = time.monotonic()

        for user, (started, num_files, num_folders, kind) in list(self.size_checks.items()):
            if now - started < timeout:
                continue

            del self.size_checks[user]

            if kind == "recheck":
                self.log("Recheck of %s: their share list didn't arrive (offline or firewalled?). "
                         "Nothing changes.", user)
                continue

            if kind == "reform":
                self.log_routine("Share list of %s didn't arrive; they stay banned.", user)
                continue

            if kind == "verify":
                if self.probed_users.get(user) != "requesting_verify":
                    continue

                if self.settings["ban_no_share_list"] and not self.is_never_ban(user) \
                        and user not in self.core.buddies.users:
                    self.punish_no_share_list(user, num_files, num_folders)
                    continue

                # Already allowed, so leave them be
                self.probed_users[user] = "okay"
                self.log_routine("Share list of %s didn't arrive; leaving them be.", user)
                continue

            if (self.probed_users.get(user) != "requesting_shares" or self.is_never_ban(user)
                    or user in self.core.buddies.users):
                continue

            counts = "%d files / %d folders" % (num_files, num_folders)

            if kind == "suspicious":
                self.pattern_flagged[user] = (num_files, num_folders, time.monotonic())
                self.punish(user, "Suspicious share pattern (%s, share list didn't arrive)" % counts,
                            "Suspicious pattern: %s · share list didn't arrive" % counts)
                continue

            if kind == "band" and self.settings["ban_no_share_list"]:
                self.punish_no_share_list(user, num_files, num_folders)
                continue

            if kind == "band":
                # They meet the minimums, so give them the benefit of the doubt
                self.log_routine("Share list of %s didn't arrive; they meet the minimums, so allowing them.", user)
                self.accept(user, num_files, num_folders)
                continue

            self.punish(user, "Leecher detected (%s, share list didn't arrive)" % counts,
                        "%s · share list didn't arrive" % counts, timed=True)

    @staticmethod
    def format_size(size):
        size = float(size)

        for unit, factor in (("TB", 1024.0 ** 4), ("GB", 1024.0 ** 3)):
            if size >= factor:
                return "%.1f %s" % (size / factor, unit)

        return "%.0f MB" % (size / 1024.0 ** 2)

    def format_share_info(self, row):
        """e.g. "312.4 GB" or "2.1 GB public, 3200 files private", from a share_sizes row."""

        text = self.format_size(row["size"])

        if row["private_files"]:
            text += " public, %d files private" % row["private_files"]

        return text

    # Notifications #

    @staticmethod
    def is_full_path(path):
        """True for a path on your computer (/data/books, C:\\Books), False for a share name."""
        return path.startswith(("/", "\\")) or path[1:2] == ":"

    @staticmethod
    def normalize_path(path):
        return path.replace("\\", "/").strip().rstrip("/").casefold()

    def entry_depth(self, entry, virtual_path, real_path):
        """How many folders deep a path is below a Free folders entry: 0 if it's the entry's
        folder itself, None if it isn't in that folder at all. An exception (!) entry is
        matched like the folder it names."""

        entry = entry.strip()

        if entry.startswith("!"):
            entry = entry[1:].strip()

        if not entry:
            return None

        # Share names are matched against the path other users see (Books\\file.pdf),
        # full paths against the file's path on this computer
        path = real_path if self.is_full_path(entry) else virtual_path

        if not path or not self.normalize_path(entry):
            return None

        return self.folder_depth(path, entry)

    @classmethod
    def folder_depth(cls, path, folder):
        """How many folders deep path is inside folder (0 = the same), or None."""

        path = cls.normalize_path(path)
        folder = cls.normalize_path(folder)

        if path == folder:
            return 0

        if folder and path.startswith(folder + "/"):
            return path.count("/") - folder.count("/")

        return None

    def is_free_file(self, virtual_path, real_path, entries=None):
        """True if the file is in one of the Free folders, which anyone can download from.
        The entry for the closest folder decides, so !PDF/Private keeps that folder
        checked even though PDF is free."""

        closest = None    # (depth, is an exception)

        for entry in self.settings["free_folders"] if entries is None else entries:
            depth = self.entry_depth(entry, virtual_path, real_path)

            if depth is None:
                continue

            exception = entry.strip().startswith("!")

            # For the same folder named both ways, the exception wins
            if closest is None or depth < closest[0] or (depth == closest[0] and exception):
                closest = (depth, exception)

        return closest is not None and not closest[1]

    def set_folder_free(self, entries, virtual_path, real_path, free):
        """Free folders entries with this folder, and everything in it, made free or not.
        Entries for folders inside it are dropped, since it now decides for all of them."""

        kept = [entry for entry in entries
                if entry.strip() and self.entry_inside(entry, virtual_path, real_path) is None]

        if self.is_free_file(virtual_path, real_path, kept) != free:
            kept.append(virtual_path if free else "!" + virtual_path)

        return kept

    def entry_inside(self, entry, virtual_path, real_path):
        """How many folders deep an entry's folder is inside this folder (0 = the folder
        itself), or None if it's somewhere else."""

        name = entry.strip()

        if name.startswith("!"):
            name = name[1:].strip()

        if not name:
            return None

        folder = real_path if self.is_full_path(name) else virtual_path
        return self.folder_depth(name, folder) if folder else None

    def upload_queued_notification(self, user, virtual_path, real_path):
        if self.is_free_file(virtual_path, real_path):
            # Anyone can have these, so this download doesn't start a check
            return

        if self.settings["save_requests"] and not self.is_never_ban(user) and self.probed_users.get(user) != "okay":
            self.remember_request(user, virtual_path)

        if self.is_never_ban(user):
            return

        if user in self.probed_users:
            if not self.is_recheck_due(user):
                return

            del self.probed_users[user]
            self.log_routine("Checking %s again, %d hours after their last check.",
                             (user, self.settings["recheck_hours"]))

        self.probed_users[user] = "requesting_stats"
        self.checked_at.pop(user, None)
        self.checked_at[user] = time.monotonic()

        while len(self.checked_at) > self.MAX_REMEMBERED_USERS * 5:
            self.checked_at.popitem(last=False)

        # Username patterns don't need share stats, so check right away
        if self.check_username(user):
            return

        if user not in self.core.users.watched:
            # Transfer manager will request the stats from the server shortly
            return

        # Cached stats may be outdated, request fresh ones
        self.core.users.request_user_stats(user)

    MAX_REMEMBERED_USERS = 1000

    def punish_no_share_list(self, user, num_files, num_folders):
        counts = "%d files / %d folders" % (num_files, num_folders)
        self.last_counts[user] = (num_files, num_folders)
        self.punish(user, "Share list didn't arrive (%s)" % counts, "%s · share list didn't arrive" % counts,
                    timed=True)

    def is_recheck_due(self, user):
        """True if a user who passed was last checked longer ago than the recheck time."""

        hours = self.settings["recheck_hours"]

        if hours <= 0 or self.probed_users.get(user) != "okay":
            return False

        checked_at = self.checked_at.get(user)

        if checked_at is None:
            # Passed without downloading first (e.g. browsed), so count from now
            self.checked_at[user] = time.monotonic()
            return False

        return time.monotonic() - checked_at >= hours * 3600

    def remember_request(self, user, virtual_path):
        if not virtual_path:
            return

        requests = self.recent_requests.pop(user, None) or deque(maxlen=BanDatabase.MAX_REQUESTS)
        requests.append((time.time(), virtual_path))
        self.recent_requests[user] = requests

        while len(self.recent_requests) > self.MAX_REMEMBERED_USERS:
            self.recent_requests.popitem(last=False)

        # Caught already, but their request still came through
        if self.database is not None and (self.database.is_active(user, "leecher")
                                          or self.database.is_active(user, "slow")):
            self.save_requests(user)

    def save_requests(self, user, extra_paths=()):
        if not self.settings["save_requests"]:
            self.recent_requests.clear()
            return

        requests = list(self.recent_requests.pop(user, ()))
        now = time.time()
        requests += [(now, path) for path in extra_paths if path]

        if requests:
            self.database.add_requests(user, requests)
            self.requests_version += 1

    @staticmethod
    def short_path(virtual_path):
        """Last folder and file name, as the other user sees them."""
        return "/".join(virtual_path.replace("\\", "/").rstrip("/").split("/")[-2:])

    def user_stats_notification(self, user, stats):
        source = stats.get("source", "server")

        if source == "peer" and self.share_list_hooked:
            # on_share_list handles it, with public and locked folders apart
            return

        # Only known once their share list was downloaded, by us or by browsing them
        shared_size = stats.get("shared_size") if source == "peer" else None

        if shared_size is not None:
            self.record_share_size(user, shared_size, stats.get("files") or 0, stats.get("dirs") or 0)

        self.check_user(
            user,
            num_files=stats.get("files", 0),
            num_folders=stats.get("dirs", 0),
            source=source,
            shared_size=shared_size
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

            # What they were downloading or had queued
            self.save_requests(user, [transfer.virtual_path for transfer in self.iter_uploads()
                                      if transfer.username == user])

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
        self.database.add_event(user, "slow", "unbanned", reason)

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
