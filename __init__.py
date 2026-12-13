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
        CREATE TABLE IF NOT EXISTS requests (
            user TEXT NOT NULL,
            path TEXT NOT NULL,
            time REAL NOT NULL,
            PRIMARY KEY (user, path)
        );
        CREATE INDEX IF NOT EXISTS events_by_type ON events (event, category, time);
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
            "SELECT bans.*, (SELECT MAX(time) FROM events e WHERE e.user = bans.user "
            "AND e.category = bans.category AND e.event = 'caught') AS banned_at "
            "FROM bans WHERE active AND (? IS NULL OR category = ?) "
            "ORDER BY expires_at IS NULL, expires_at, user", (category, category)).fetchall()

    def get_expired(self, category, now):
        return self.connection.execute(
            "SELECT * FROM bans WHERE active AND category = ? AND expires_at <= ?", (category, now)).fetchall()

    def save(self, user, category, reason, offences, expires_at, banned=True, ignored=True):
        self.changes += 1
        self.connection.execute(
            "INSERT OR REPLACE INTO bans VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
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


def add(box, widget):
    # GTK 4 / GTK 3
    (box.append if hasattr(box, "append") else box.add)(widget)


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
        self.scrolled_window = Gtk.ScrolledWindow(
            child=self.list_box, hexpand=True, vexpand=True, min_content_height=125,
            hscrollbar_policy=Gtk.PolicyType.NEVER, visible=True
        )

        try:
            self.create_menu()
        except Exception as error:
            # The list works without it
            plugin.log("Right-click menu isn't available: %s", error)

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

    def build_row(self, user, lines, tooltip=None, status_text=None):
        """Row with the name, dimmed lines below it and an optional status on the right."""

        from gi.repository import Gtk, Pango

        box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=10, margin_end=10, visible=True)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, visible=True)
        add(details, Gtk.Label(label=user, xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=True))

        for line in lines:
            if line:
                label = Gtk.Label(label=line, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, visible=True)
                label.get_style_context().add_class("dim-label")
                add(details, label)

        status = Gtk.Label(label=status_text or "", xalign=1, visible=True)
        add(box, details)
        add(box, status)

        if tooltip:
            box.set_tooltip_text(tooltip)

        return Gtk.ListBoxRow(child=box, visible=True), status

    def wanted_line(self, paths):
        if not paths:
            return None

        more = " (+%d more)" % (len(paths) - 1) if len(paths) > 1 else ""
        return "Wanted: %s%s" % (self.plugin.short_path(paths[0]), more)

    # Filters #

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
        menu.toggle_user_items()

        plugin = self.plugin
        menu.actions["Ban Permanently"].set_enabled(
            not all(plugin.is_permanently_banned(name) for name in self.menu_users))
        menu.actions["Unban"].set_enabled(any(plugin.is_banned_by_plugin(name) for name in self.menu_users))
        menu.actions["Add to Never Ban List"].set_enabled(
            not all(plugin.is_never_ban(name) for name in self.menu_users))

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

        self.ban_filter = "all"
        self.ban_number = 0     # 0: any, otherwise 1st, 2nd… ban (the last choice includes higher ones)
        self.sort_order = "unban"
        self.requests = None    # (database version, {user: [path, ...]})
        self.search_entry.set_placeholder_text("Search names, reasons or files…")

        self.scrolled_window.get_style_context().add_class("border-bottom")

        buttons = Gtk.Box(spacing=6, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, visible=True)
        self.unban_selected = Gtk.Button(label="Unban Selected", sensitive=False, visible=True)
        self.unban_selected.connect("clicked", self.on_unban_selected)
        self.unban_all = Gtk.Button(label="Unban All…", visible=True)
        self.unban_all.connect("clicked", self.on_unban_all)

        for button in (self.unban_selected, self.unban_all):
            button.get_style_context().add_class("flat")
            add(buttons, button)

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
        self.refresh(force=True)

    def on_sort_order(self, combo):
        self.sort_order = combo.get_active_id() or "unban"
        self.refresh(force=True)

    def get_filtered_records(self, all_records):
        """Records that match the Timer/Permanent filter and the ban number, before the search."""

        records = self.plugin.filter_bans(all_records, self.ban_filter)

        if self.ban_number:
            last = self.plugin.BAN_NUMBERS[-1][0]
            records = [record for record in records
                       if (max(record["offences"], 1) >= last if self.ban_number == last
                           else max(record["offences"], 1) == self.ban_number)]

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
            self.refresh(force=True)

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
        elif self.ban_number:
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
            parent=self.parent,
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
        search = self.get_search_text()

        if search:
            records = [record for record in records
                       if self.matches(search, (record["user"], record["reason"], *requests.get(record["user"], ())))]

        if search or self.ban_number:
            self.unban_all.set_label("Unban All Shown…")

        records = self.sort_records(records)
        self.unban_all.set_sensitive(bool(records))

        if len(records) > plugin.MAX_LISTED_BANS:
            summary_text += " Showing the first %d." % plugin.MAX_LISTED_BANS
            records = records[:plugin.MAX_LISTED_BANS]

        self.summary.set_label(summary_text)
        keys = [(record["user"], record["category"], record["reason"], record["offences"],
                 tuple(requests.get(record["user"], ())), record["banned_at"]) for record in records]

        if keys != self.keys:
            self.update_rows(keys)

        for record, key in zip(records, keys):
            self.rows[key][1].set_label(plugin.format_ban_status(record))

    def create_row(self, key):
        plugin = self.plugin
        user, _category, reason, offences, paths, banned_at = key

        if offences > 1:
            reason = "%s ban · %s" % (plugin.ordinal(offences), reason)

        if banned_at:
            reason = "%s · caught %s" % (reason, plugin.format_time(banned_at))

        tooltip = None

        if paths:
            tooltip = "Files %s wanted, most recent first:\n%s" % (user, "\n".join(paths))

        return self.build_row(user, (reason, self.wanted_line(paths)), tooltip)


class HistoryView(UserList):
    """Everyone in the database: why they were caught, how often, which files they wanted
    and when they were unbanned."""

    MAX_LISTED = 500
    EVENT_NAMES = {"caught": "Caught", "unbanned": "Unbanned", "reformed": "Started sharing"}

    def __init__(self, plugin, parent, application):
        from gi.repository import Gtk

        super().__init__(plugin, parent, application)

        self.loaded = None      # (database changes, search text, files shown, filters) the rows are from
        self.status_filter = "all"
        self.ban_number = 0     # 0: any, otherwise caught once, twice… (the last choice includes more)
        self.sort_order = "recent"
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
        self.create_combo(combo_box, "Sort by:", plugin.HISTORY_SORT_ORDERS, self.sort_order, self.on_sort_order)

        for widget in (self.heading, self.summary, self.search_entry, filter_box, combo_box,
                       Gtk.Frame(child=self.scrolled_window, visible=True)):
            add(self.widget, widget)

        self.refresh(force=True)

    def on_status_filter(self, button, status_filter):
        # Also called for the button that was turned off
        if button.get_active():
            self.status_filter = status_filter
            self.refresh(force=True)

    def on_ban_number(self, combo):
        self.ban_number = int(combo.get_active_id() or 0)
        self.refresh(force=True)

    def on_sort_order(self, combo):
        self.sort_order = combo.get_active_id() or "recent"
        self.refresh(force=True)

    def get_status(self, record):
        """timed or permanent while banned now, otherwise unbanned."""

        if record["active"] and self.plugin.is_punished(record["user"]):
            return "permanent" if record["expires_at"] is None else "timed"

        return "unbanned"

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
        state = (database.changes, search, show_files, self.status_filter, self.ban_number, self.sort_order)

        if state == self.loaded:
            return

        self.loaded = state
        records = database.get_history()
        requests = database.get_requests({record["user"] for record in records}) if show_files else {}
        users = {record["user"] for record in records}

        self.heading.set_markup("<big><b>%d</b></big> users in history" % len(users))

        statuses = {(record["user"], record["category"]): self.get_status(record) for record in records}

        for status_filter, label in plugin.HISTORY_FILTERS:
            count = sum(1 for status in statuses.values() if status_filter in ("all", status))
            self.radios[status_filter].set_label("%s (%d)" % (label, count))

        if self.status_filter != "all":
            records = [record for record in records
                       if statuses[record["user"], record["category"]] == self.status_filter]

        records = [record for record in records if self.matches_ban_number(record)]

        if search:
            records = [record for record in records
                       if self.matches(search, (record["user"], record["reason"], record["unban_reason"],
                                                *requests.get(record["user"], ())))]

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
                 tuple(requests.get(record["user"], ()))) for record in records]

        if keys != self.keys:
            self.update_rows(keys)

    def create_row(self, key):
        plugin = self.plugin
        (user, category, reason, _offences, active, expires_at, times, last_caught, unbanned_at,
         unban_reason, ended_at, paths) = key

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

        lines = ["%s · %s" % (caught, reason), status, self.wanted_line(paths)]

        timeline = []

        for event in plugin.database.get_events(user):
            name = self.EVENT_NAMES.get(event["event"], event["event"])
            details = ": " + event["reason"] if event["reason"] else ""
            timeline.append("%s  %s%s" % (plugin.format_time(event["time"]), name, details))

        tooltip = "\n".join(timeline)

        if paths:
            tooltip += "\n\nFiles wanted, most recent first:\n" + "\n".join(paths)

        return self.build_row(user, lines, tooltip.strip() or None)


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

            treeview = self.dialog.option_widgets[name]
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

        for view in (self.view, self.history):
            if view is not None:
                view.refresh(force)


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

        # Nicotine+ moves the title to the header bar, if that is enabled
        self.toolbar = Gtk.Box(visible=False)
        toolbar_content = Gtk.Box(hexpand=True, spacing=6, margin_top=6, margin_bottom=6, margin_start=6,
                                  margin_end=6, visible=True)
        self.toolbar_start_content = Gtk.Box(hexpand=True, visible=True)
        self.toolbar_end_content = Gtk.Box(valign=Gtk.Align.CENTER, visible=True)

        title = Gtk.Label(label=self.TITLE, margin_start=6, visible=True)
        title.get_style_context().add_class("title")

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
            (self.toolbar_start_content, title),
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
        dialog.plugin_id = self.plugin.internal_name
        dialog.plugin_settings = self.plugin.metasettings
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

    # Ban number filter on the detected users page. The last one includes higher numbers.
    BAN_NUMBERS = ((0, "Any"), (1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th or more"))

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
    )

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
    SETTINGS_PAGES = (
        ("General", ("num_files", "num_folders", "ban_leechers", "ignore_leechers", "ban_block_ip",
                     "auto_unban", "save_requests", "main_tab")),
        ("Ban timer", ("leech_unban", "leech_unban_time", "leech_unban_unit", "leech_escalate",
                       "leech_repeat_lengths", "forget_days")),
        ("Never ban", ("never_ban", "never_ban_removed")),
        ("Permanent bans", ("permanent_bans",)),
        ("Message", ("send_message_to_leechers", "open_private_chat", "message")),
        ("Suspicious shares", ("enable_sus_detector", "sus_pattern_1000_50", "sus_divisible_by_25",
                               "sus_more_folders_than_files", "ban_circumvention", "circumvention_window",
                               "sus_custom_patterns")),
        ("Bots", ("sus_username_u13", "bot_username_prefixes", "bot_username_patterns")),
        ("Slow users", ("speed_ban", "speed_ignore", "speed_exempt_buddies", "speed_min", "speed_unit",
                        "speed_period", "speed_period_unit", "speed_require_threshold", "speed_min_downloads",
                        "speed_min_size", "speed_min_size_unit", "speed_unban", "speed_unban_time",
                        "speed_unban_unit", "speed_send_message", "speed_message")),
        ("Detected users", ("detected_leechers",)),
        ("History", ()),
    )

    # Headings shown above these options, to split up long pages
    SETTINGS_HEADINGS = {
        "speed_require_threshold": "Threshold",
        "speed_unban": "Unban and message",
    }

    # The tab in the main window starts with the list of detected users
    LIST_PAGE = "Detected users"
    HISTORY_PAGE = "History"
    LIST_PAGES = (LIST_PAGE, HISTORY_PAGE)
    # Settings pages without the last two (detected users and history), which come first in the tab
    TAB_PAGES = ((LIST_PAGE, ()), (HISTORY_PAGE, ()), *SETTINGS_PAGES[:-2], ("Edit list", ("detected_leechers",)))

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
            "save_requests": True,
            "main_tab": True,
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
            "permanent_bans": [],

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

        self.commands = {
            "al": {
                "aliases": ["antileecher"],
                "callback": self.al_command,
                "description": "Anti-Leecher: show status, why a user was caught, unban or never ban them",
                "parameters": ["<status|why|unban|never>", "[user]"]
            }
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
            "permanent_bans": {
                "description": "Ban these users permanently. No timer, and sharing enough doesn't unban them. "
                               "Only Unban, or the Never ban list, lifts the ban.",
                "type": "list string"
            },
            "save_requests": {
                "description": "Show which files detected users tried to download",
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
        self.known_leechers = set(self.settings["detected_leechers"])
        self.last_tick = time.monotonic()
        self.timer_id = events.schedule(delay=self.CHECK_INTERVAL, callback=self.tick, repeat=True)
        self.update_main_tab()

    def disable(self):
        if self.timer_id is not None:
            events.cancel_scheduled(self.timer_id)
            self.timer_id = None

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

    def process_permanent_bans(self):
        """Ban users on the permanent ban list who aren't banned permanently yet, including
        users added in the settings and users whose ban had a timer."""

        for entry in list(self.settings["permanent_bans"]):
            user = entry.strip()

            if not user or self.is_never_ban(user):
                continue

            record = self.database.get(user, "leecher")

            if record is not None and record["active"] and record["expires_at"] is None:
                continue

            self.apply_permanent_ban(user, record)

    def apply_permanent_ban(self, user, record):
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
        self.database.save(user, "leecher", self.PERMANENT_REASON, offences if was_active else offences + 1, None)
        self.database.add_event(user, "leecher", "caught", self.PERMANENT_REASON)

        self.log("%s: %s. Action: %s.", (self.PERMANENT_REASON, user, ", ".join(actions)))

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
            if dialog.plugin_id != plugin.internal_name:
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
            if dialog.plugin_id != plugin.internal_name:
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

        self.restore_dialog_size()
        self.dialog_form = None

    def enlarge_dialog(self, dialog):
        self.resized_dialog = (dialog, dialog.default_width, dialog.default_height)
        dialog.default_width = self.SETTINGS_WIDTH
        dialog.default_height = self.SETTINGS_HEIGHT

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
        ("bot_username_prefixes", "bot names"),
        ("bot_username_patterns", "bot name patterns"),
        ("sus_custom_patterns", "suspicious share patterns"),
    )
    EXPORT_FORMAT = "anti-leecher-lists"
    MAX_IMPORT_SIZE = 5 * 1024 * 1024

    def build_backup_row(self, form, parent, page):
        from gi.repository import Gtk

        row = Gtk.Box(spacing=12, margin_top=12, visible=True)
        label = Gtk.Label(
            label="Export or import the Never ban list, bot names and patterns, and suspicious share patterns",
            xalign=0, wrap=True, hexpand=True, visible=True)
        export_button = Gtk.Button(label="Export…", valign=Gtk.Align.CENTER, visible=True)
        import_button = Gtk.Button(label="Import…", valign=Gtk.Align.CENTER, visible=True)
        export_button.connect("clicked", self.on_export, form, parent)
        import_button.connect("clicked", self.on_import, form, parent)

        for widget in (label, export_button, import_button):
            add(row, widget)

        add(page, row)

    def show_message(self, parent, title, message):
        from pynicotine.gtkgui.widgets.dialogs import MessageDialog
        MessageDialog(parent=parent, title=title, message=message).present()

    def on_export(self, _button, form, parent):
        from pynicotine.gtkgui.widgets.filechooser import FileChooserSave

        FileChooserSave(
            parent=parent, callback=self.on_export_selected, callback_data=(form, parent),
            title="Export Anti-Leecher Lists", initial_file="anti-leecher-lists.json"
        ).present()

    def on_export_selected(self, selected, data):
        form, parent = data

        try:
            count = self.export_lists(selected[0], form)
        except (OSError, ValueError) as error:
            self.show_message(parent, "Export Failed", str(error))
            return

        self.log("Exported %d entries to %s", (count, selected[0]))
        self.show_message(parent, "Export Done", "Saved %d entries to %s" % (count, selected[0]))

    def export_lists(self, path, form):
        """Saves the lists as shown, including changes that weren't applied yet."""

        data = {"format": self.EXPORT_FORMAT, "version": 1}

        for name, _label in self.EXPORTED_LISTS:
            data[name] = list(dict.fromkeys(form.read(name)))

        temp_path = path + ".tmp"

        with open(temp_path, "w", encoding="utf-8") as file_handle:
            json.dump(data, file_handle, indent=2, ensure_ascii=False)
            file_handle.write("\n")

        os.replace(temp_path, path)
        return sum(len(data[name]) for name, _label in self.EXPORTED_LISTS)

    def on_import(self, _button, form, parent):
        from pynicotine.gtkgui.widgets.filechooser import FileChooser

        FileChooser(
            parent=parent, callback=self.on_import_selected, callback_data=(form, parent),
            title="Import Anti-Leecher Lists"
        ).present()

    def on_import_selected(self, selected, data):
        form, parent = data

        try:
            added = self.import_lists(selected[0], form)
        except (OSError, ValueError) as error:
            self.show_message(parent, "Import Failed", "Couldn't read %s: %s" % (selected[0], error))
            return

        total = sum(added.values())

        if not total:
            self.show_message(parent, "Nothing to Import", "Everything in this file is already in your lists.")
            return

        details = ", ".join("%d %s" % (count, label) for (name, label) in self.EXPORTED_LISTS
                            for count in (added[name],) if count)
        self.show_message(parent, "Imported", "Added %s.\n\nClick Apply to keep them." % details)

    def import_lists(self, path, form):
        """Adds the entries that are missing to the lists shown. Nothing is removed,
        and nothing is saved until the user clicks Apply."""

        if os.path.getsize(path) > self.MAX_IMPORT_SIZE:
            raise ValueError("the file is too large")

        with open(path, encoding="utf-8") as file_handle:
            data = json.load(file_handle)

        if not isinstance(data, dict) or data.get("format") != self.EXPORT_FORMAT:
            raise ValueError("this isn't an Anti-Leecher lists file")

        added = {}

        for name, _label in self.EXPORTED_LISTS:
            entries = data.get(name, [])

            if not isinstance(entries, list):
                raise ValueError("'%s' isn't a list" % name)

            treeview = form.dialog.option_widgets[name]
            shown = set(form.read(name))
            added[name] = 0

            for entry in entries:
                if not isinstance(entry, str):
                    continue

                entry = entry.strip()[:500]

                if entry and entry not in shown:
                    shown.add(entry)
                    treeview.row_id += 1
                    treeview.add_row([entry, treeview.row_id], select_row=False)
                    added[name] += 1

        return added

    def refresh_views(self, force=False):
        """Update the lists of detected users that are on screen."""

        for view in (self.dialog_form, self.main_tab):
            if view is not None:
                view.refresh(force)

    # Chat commands #

    def al_command(self, args, user=None, room=None):
        """/al status, /al why <user>, /al unban <user>, /al never <user>. In a private
        chat, the user defaults to the person you're chatting with."""

        action, _separator, target = args.strip().partition(" ")
        target = target.strip() or user

        if self.database is None:
            return False

        if action == "status":
            self.output(self.format_status())
            return True

        if not target:
            self.output("Usage: /al %s <user>" % action)
            return False

        if action == "why":
            for line in self.describe_user(target):
                self.output(line)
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
        names = [name for name, data in dialog.plugin_settings.items() if data.get("type")]

        if len(rows) != len(names):
            raise RuntimeError("unexpected dialog layout")

        widgets = dict(zip(names, rows))
        listed = {name for _title, page_names in menu_pages for name in page_names}
        pages = [*menu_pages, ("Other", [name for name in names if name not in listed])]

        stack = Gtk.Stack(hexpand=True, vexpand=True, vhomogeneous=False, visible=True)
        sidebar = Gtk.StackSidebar(stack=stack, visible=True)
        layout = Gtk.Box(spacing=18, visible=True)

        for row in rows:
            container.remove(row)

        for title, page_names in pages:
            page_rows = [widgets[name] for name in page_names if name in widgets]

            if not page_rows and title not in self.LIST_PAGES:
                continue

            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=True)

            application = dialog.application

            if title == self.LIST_PAGE:
                form.view = BanListView(self, parent, application)
                add(page, form.view.widget)

            elif title == self.HISTORY_PAGE:
                form.history = HistoryView(self, parent, application)
                add(page, form.history.widget)

            for name in page_names:
                if name not in widgets:
                    continue

                if name in self.SETTINGS_HEADINGS:
                    heading = Gtk.Label(label=self.SETTINGS_HEADINGS[name], xalign=0, margin_top=12,
                                        visible=True)
                    heading.get_style_context().add_class("heading")
                    add(page, heading)

                add(page, widgets[name])

            if title == "General":
                self.build_backup_row(form, parent, page)

            stack.add_titled(page, title, title)

        # Allow removing several users at once from the normal list as well
        dialog.option_widgets["detected_leechers"].widget.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)

        content = stack

        if scrolled:
            # The settings dialog scrolls by itself
            content = Gtk.ScrolledWindow(
                child=stack, hexpand=True, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, visible=True)
            stack.connect("notify::visible-child", lambda *_args: content.get_vadjustment().set_value(0))

        add(layout, sidebar)
        add(layout, content)
        form.layout = layout
        form.stack = stack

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
            self.process_leech_unbans()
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
        self.save_requests(user)

        if offences > 1:
            actions.append("%s ban" % self.ordinal(offences))

        if ban_seconds is not None:
            actions.append("expires in %s" % self.format_duration(ban_seconds))

        self.log("%s: %s. Action: %s.", (reason, user, ", ".join(actions) or "logged only"))

    def accept(self, user, num_files, num_folders, is_buddy=False):
        self.recent_requests.pop(user, None)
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

        if self.is_permanently_banned(user):
            # Banned by hand, so sharing enough doesn't unban them
            self.probed_users[user] = "processed_leecher"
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
        if self.settings["save_requests"] and not self.is_never_ban(user) and self.probed_users.get(user) != "okay":
            self.remember_request(user, virtual_path)

        if self.is_never_ban(user):
            return

        if user in self.probed_users:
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

    MAX_REMEMBERED_USERS = 1000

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
