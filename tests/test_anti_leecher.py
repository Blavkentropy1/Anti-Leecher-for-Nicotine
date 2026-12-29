"""Tests for Anti-Leecher for Nicotine.

Run from anywhere, with Nicotine+ installed:

    python3 tests/test_anti_leecher.py

They load the plugin with a stand-in for Nicotine+'s core and an in-memory ban
database, so they need no Soulseek connection and change nothing on disk.
"""

import importlib.util
import os
import shutil
import sqlite3
import tempfile
import time
import types
import unittest
import warnings

# Every temporary file of these tests goes in one folder, removed at the end (they used to
# pile up: 70 MB a run)
TEST_TEMP = tempfile.mkdtemp(prefix="anti-leecher-tests-")
tempfile.tempdir = TEST_TEMP


def tearDownModule():
    shutil.rmtree(TEST_TEMP, ignore_errors=True)


# The tests leave their in-memory databases to the garbage collector
warnings.simplefilter("ignore", ResourceWarning)

PLUGIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "__init__.py")

spec = importlib.util.spec_from_file_location("anti_leecher", PLUGIN_FILE)
al = importlib.util.module_from_spec(spec)
spec.loader.exec_module(al)
al.screen_size = lambda: None     # window sizes as set, whatever screen runs the tests

MB = 1024 ** 2


class FakeNetworkFilter:

    def __init__(self):
        self.banned = set()
        self.ignored = set()
        self.ip_banned = set()

    def ban_user(self, user):
        self.banned.add(user)

    def unban_user(self, user):
        self.banned.discard(user)

    def ignore_user(self, user):
        self.ignored.add(user)

    def unignore_user(self, user):
        self.ignored.discard(user)

    def ban_user_ip(self, user):
        self.ip_banned.add(user)

    def unban_user_ip(self, user=None, ip_address=None):
        self.ip_banned.discard(user)
        self.unblocked_ips = getattr(self, "unblocked_ips", []) + ([ip_address] if ip_address else [])

    def is_user_banned(self, user):
        return user in self.banned

    def is_user_ignored(self, user):
        return user in self.ignored

    def is_user_ip_banned(self, user):
        return user in self.ip_banned


def make_plugin(**settings):
    """A plugin with the default settings plus these, as after Nicotine+ loads them."""

    plugin = al.Plugin.__new__(al.Plugin)
    al.Plugin.__init__(plugin)
    plugin.core = types.SimpleNamespace(
        network_filter=FakeNetworkFilter(),
        buddies=types.SimpleNamespace(users={}),
        userbrowse=types.SimpleNamespace(request_user_shares=lambda user: None),
        users=types.SimpleNamespace(watched=set(), request_user_stats=lambda user: None),
    )
    plugin.database = al.BanDatabase(":memory:")
    plugin.logs = []
    plugin.log = lambda message, args=(): plugin.logs.append(message % args if args else message)
    plugin.messaged = []
    plugin.send_pm = plugin.messaged.append
    plugin.output_lines = []
    plugin.output = plugin.output_lines.append
    plugin.refresh_views = lambda force=False: None
    plugin.share_list_hooked = True
    plugin.settings.update(settings)
    return plugin


def server_stats(plugin, user, files, folders):
    """The user asks to download and the server reports their share counts."""
    plugin.probed_users[user] = "requesting"
    plugin.user_stats_notification(user, {"files": files, "dirs": folders, "source": "server"})


def share_list(plugin, user, public, private=(0, 0)):
    """The user's share list arrives: (files, folders) public and locked."""

    def folders(files, count):
        return [("folder%d" % index, [(1, "file", 8 * MB, "", {})] * (files // count + (index < files % count)))
                for index in range(count)] if count else []

    plugin.on_share_list(types.SimpleNamespace(username=user, list=folders(*public), privatelist=folders(*private)))


def later_server_stats(plugin, user, files, folders):
    """New server counts for a user already dealt with (e.g. they ask again)."""
    plugin.user_stats_notification(user, {"files": files, "dirs": folders, "source": "server"})


def is_banned(plugin, user):
    return plugin.core.network_filter.is_user_banned(user)


class StatusTest(unittest.TestCase):

    def test_status_lines(self):
        plugin = make_plugin()
        self.assertEqual(plugin.status_lines(), ["🛡 Anti-Leecher: 0 banned now"])
        plugin.database.save("leech", "leecher", "0 files / 0 folders", 1, None)
        self.assertEqual(plugin.status_lines(), ["🛡 Anti-Leecher: 1 banned now"])


class DefaultsTest(unittest.TestCase):

    def test_recommended_setup(self):
        defaults = make_plugin().default_settings
        expected = {
            "num_files": 1000, "num_folders": 50,
            "ban_leechers": True, "ignore_leechers": True, "ban_block_ip": True,
            "send_message_to_leechers": False,
            "sus_pattern_1000_50": True, "sus_double_check": True, "check_all_users": True,
            "sus_username_u13": True, "bot_username_prefixes": ["slsk-"],
            "leech_unban": True, "leech_unban_time": "1", "leech_unban_unit": "Hours",
            "leech_escalate": True, "leech_repeat_lengths": "7d, 30d, 90d",
            "size_min_gb": 0, "quiet_log": False, "recheck_hours": 24, "ban_no_share_list": False,
        }

        for name, value in expected.items():
            self.assertEqual(defaults[name], value, name)

    def test_every_option_is_on_one_page(self):
        plugin = make_plugin()
        placed = [name for _title, names in plugin.SETTINGS_PAGES for name in names]
        self.assertEqual(len(placed), len(set(placed)), "an option is on two pages")

        missing = [name for name, meta in plugin.metasettings.items()
                   if meta.get("type") and name not in placed and name not in plugin.HIDDEN_OPTIONS]
        self.assertEqual(missing, [])


class CheckTest(unittest.TestCase):

    def test_leecher_is_banned_ignored_and_ip_blocked_for_an_hour(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)

        network_filter = plugin.core.network_filter
        self.assertIn("leech", network_filter.banned)
        self.assertIn("leech", network_filter.ignored)
        self.assertIn("leech", network_filter.ip_banned)
        self.assertEqual(plugin.messaged, [])

        record = plugin.database.get("leech", "leecher")
        self.assertAlmostEqual(record["expires_at"] - time.time(), 3600, delta=5)

    def test_sharer_is_allowed(self):
        plugin = make_plugin()
        server_stats(plugin, "sharer", 4000, 200)
        share_list(plugin, "sharer", (4000, 200))
        self.assertFalse(is_banned(plugin, "sharer"))

    def test_1000_50_is_double_checked_before_banning(self):
        plugin = make_plugin()
        server_stats(plugin, "fake", 1000, 50)
        self.assertFalse(is_banned(plugin, "fake"), "banned before the double check")

        share_list(plugin, "fake", (1000, 50))
        self.assertTrue(is_banned(plugin, "fake"))

    def test_mostly_private_share_is_banned(self):
        plugin = make_plugin()
        server_stats(plugin, "private", 2500, 120)
        share_list(plugin, "private", (10, 1), (2490, 119))
        self.assertTrue(is_banned(plugin, "private"))

    def test_spoofed_counts_are_banned(self):
        plugin = make_plugin()
        server_stats(plugin, "spoofer", 8000, 300)
        share_list(plugin, "spoofer", (90, 4))
        self.assertTrue(is_banned(plugin, "spoofer"))

    def test_server_counts_dont_unban_a_spoofer(self):
        # 7thOly, 2026-12-17: banned for spoofing, then unbanned in the same second by the
        # server's numbers, which were the spoofed ones
        plugin = make_plugin()
        requested = []
        plugin.core.userbrowse.request_user_shares = requested.append
        server_stats(plugin, "7thOly", 32843, 60)
        share_list(plugin, "7thOly", (112, 60))
        self.assertTrue(is_banned(plugin, "7thOly"))
        requested.clear()

        later_server_stats(plugin, "7thOly", 32843, 60)
        self.assertTrue(is_banned(plugin, "7thOly"))
        self.assertTrue(plugin.core.network_filter.is_user_ip_banned("7thOly"))
        self.assertEqual(requested, ["7thOly"], "their share list decides")
        later_server_stats(plugin, "7thOly", 32843, 60)
        self.assertEqual(requested, ["7thOly"], "asked once")

        # Mostly locked: still not enough in public
        share_list(plugin, "7thOly", (112, 59), (32820, 5410))
        self.assertTrue(is_banned(plugin, "7thOly"))
        events = [row["event"] for row in plugin.database.connection.execute(
            "SELECT event FROM events WHERE user = '7thOly' ORDER BY time")]
        self.assertEqual(events, ["caught"])
        self.assertFalse(any("meets requirements" in line for line in plugin.logs))

    def test_banned_leecher_unbanned_when_their_share_list_passes(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        self.assertTrue(is_banned(plugin, "leech"))

        later_server_stats(plugin, "leech", 4000, 200)
        self.assertTrue(is_banned(plugin, "leech"), "not on the server's word")
        share_list(plugin, "leech", (4000, 200))
        self.assertFalse(is_banned(plugin, "leech"))
        self.assertFalse(plugin.core.network_filter.is_user_ip_banned("leech"))
        self.assertIn("Now meets requirements: leech. Action: unbanned, unignored, IP unblocked.", plugin.logs)

    def test_banned_leecher_stays_banned_if_share_list_never_comes(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        later_server_stats(plugin, "leech", 4000, 200)
        time_out_share_lists(plugin)
        self.assertTrue(is_banned(plugin, "leech"))
        self.assertEqual(plugin.size_checks, {})

    def test_bot_name_is_banned(self):
        plugin = make_plugin()
        plugin.probed_users["slsk-bot"] = "requesting_stats"
        plugin.check_username("slsk-bot")
        self.assertTrue(is_banned(plugin, "slsk-bot"))

    def test_minimums_win_when_gb_is_0(self):
        plugin = make_plugin(size_check=True, size_min_gb=0)
        server_stats(plugin, "bigfiles", 555, 59)
        share_list(plugin, "bigfiles", (555, 60))
        self.assertTrue(is_banned(plugin, "bigfiles"))



def named_share_list(plugin, user, folders):
    """The user's share list arrives: [(folder path, files)], all public."""
    plugin.on_share_list(types.SimpleNamespace(username=user, privatelist=[], list=[
        (path, [(1, "file", 8 * MB, "", {})] * count) for path, count in folders]))


class DownloadsOnlyTest(unittest.TestCase):
    DOWNLOADS = [("Soulseek Downloads\\complete\\anna\\Album %d" % index, 25) for index in range(80)]
    LIBRARY = [("Music\\Artist %d\\Album" % index, 25) for index in range(80)]

    def test_off_by_default(self):
        plugin = make_plugin()
        self.assertFalse(plugin.settings["ban_downloads_only"])
        server_stats(plugin, "dl", 2000, 80)
        named_share_list(plugin, "dl", self.DOWNLOADS)
        self.assertFalse(is_banned(plugin, "dl"))

    def test_downloads_folder_only_is_banned(self):
        plugin = make_plugin(ban_downloads_only=True)
        server_stats(plugin, "dl", 2000, 80)
        self.assertFalse(is_banned(plugin, "dl"), "meets the minimums: downloads while checked")
        named_share_list(plugin, "dl", self.DOWNLOADS)
        self.assertTrue(is_banned(plugin, "dl"))
        record = plugin.database.get("dl", "leecher")
        self.assertAlmostEqual(record["expires_at"] - time.time(), 3600, delta=5)    # the usual timed ban
        self.assertTrue(any("Blocked folder structure (2000 files / 80 folders, 100% in Soulseek Downloads)"
                            in line for line in plugin.logs), plugin.logs)

    def test_shown_by_the_history_filter(self):
        self.assertIn(("downloads", "Folder structure"), al.Plugin.HISTORY_FILTERS)
        plugin = make_plugin(ban_downloads_only=True)
        server_stats(plugin, "dl", 2000, 80)
        named_share_list(plugin, "dl", self.DOWNLOADS)
        server_stats(plugin, "leech", 300, 10)
        reasons = {record["user"]: record["reason"] for record in plugin.database.get_history()}
        self.assertTrue(reasons["dl"].startswith(al.Plugin.DOWNLOADS_REASON))
        self.assertFalse(reasons["leech"].startswith(al.Plugin.DOWNLOADS_REASON))

    def test_real_library_passes(self):
        plugin = make_plugin(ban_downloads_only=True)
        server_stats(plugin, "fan", 4000, 160)
        named_share_list(plugin, "fan", self.LIBRARY + self.DOWNLOADS)   # half is downloads
        self.assertFalse(is_banned(plugin, "fan"))

    def test_percent_decides(self):
        plugin = make_plugin(ban_downloads_only=True, downloads_only_percent=95)
        server_stats(plugin, "most", 2000, 80)
        named_share_list(plugin, "most", self.DOWNLOADS[:74] + self.LIBRARY[:6])   # 92.5%
        self.assertFalse(is_banned(plugin, "most"))

    def test_buddies_and_never_ban_are_safe(self):
        plugin = make_plugin(ban_downloads_only=True, never_ban=["friend"])
        plugin.core.buddies.users["buddy"] = None
        for user in ("friend", "buddy"):
            server_stats(plugin, user, 2000, 80)
            named_share_list(plugin, user, self.DOWNLOADS)
            self.assertFalse(is_banned(plugin, user), user)

    def test_browsing_someone_doesnt_ban_them(self):
        plugin = make_plugin(ban_downloads_only=True)
        named_share_list(plugin, "stranger", self.DOWNLOADS)
        self.assertFalse(is_banned(plugin, "stranger"))

    def test_recheck_bans_downloads_only(self):
        plugin = make_plugin(ban_downloads_only=True)
        plugin.recheck_users(["dl"])
        named_share_list(plugin, "dl", self.DOWNLOADS)
        self.assertTrue(is_banned(plugin, "dl"))

    def test_folder_names(self):
        share = al.downloads_share
        names = ["Downloads", "complete"]
        self.assertEqual(share([("C:/Users/x/Downloads/Album", [1] * 10)], names), (1.0, "Downloads"))
        self.assertEqual(share([("Soulseek Downloads\\complete\\u\\A", [1] * 3), ("Music\\B", [1])], names),
                         (0.75, "complete"))
        self.assertEqual(share([("Music\\Downloads Archive\\A", [1] * 5)], names), (0.0, None))  # whole names only
        self.assertEqual(share([], names), (0.0, None))
        self.assertEqual(share([("C:/Users/x/DOWNLOADS/Album", [1])], names), (1.0, "Downloads"))  # any case

    def test_regex_entries(self):
        share = al.downloads_share
        self.assertEqual(share([("Music\\MyDownloads\\A", [1] * 4)], ["re:download"]), (1.0, "re:download"))
        self.assertEqual(share([("Soulseek Downloads\\complete\\u\\A", [1])], ["re:^soulseek downloads/(in)?complete/"]),
                         (1.0, "re:^soulseek downloads/(in)?complete/"))
        self.assertEqual(share([("Music\\complete\\A", [1])], ["re:^soulseek downloads/"]), (0.0, None))
        self.assertEqual(share([("Music\\A", [1])], ["RE:  ^music/"]), (1.0, "RE:  ^music/"))   # prefix any case

    def test_bad_patterns_are_skipped(self):
        rules, skipped = al.folder_rules(["re:(", "re:.*", "re:", "Downloads", ""])
        self.assertEqual([label for label, _match in rules], ["Downloads"])
        self.assertEqual([entry for entry, _why in skipped], ["re:(", "re:.*", "re:"])
        self.assertEqual(al.downloads_share([("Music\\A", [1])], ["re:.*"]), (0.0, None))   # never everyone
        problems = make_plugin().find_setting_problems(dict(make_plugin().settings, downloads_folder_names=["re:("]))
        self.assertTrue(any("re:(" in problem and "Share checks" in problem for problem in problems), problems)

    def test_old_reason_still_filtered(self):
        self.assertTrue("Downloads folder only: 10 files".startswith(al.Plugin.DOWNLOADS_REASONS))

class BanByHandTest(unittest.TestCase):

    def test_ban_choices_follow_the_ban_timer(self):
        plugin = make_plugin()
        labels = [label for _choice, label in plugin.get_ban_choices()]
        self.assertEqual(labels, ["1st ban (1 hour)", "2nd ban (7 days)", "3rd ban (30 days)",
                                  "4th ban (90 days)", "Permanent (stays banned until you unban them)"])

        plugin.settings["leech_unban"] = False
        self.assertEqual([choice for choice, _label in plugin.get_ban_choices()], [plugin.PERMANENT_BAN])

    def test_next_ban_goes_up_the_ladder_then_permanent(self):
        plugin = make_plugin()
        picked = []

        for _round in range(6):
            choice = plugin.get_next_ban_choice(["leechy"])
            picked.append(choice)
            plugin.ban_as_leecher("leechy", choice)

            if not plugin.is_permanently_banned("leechy"):
                # Let the ban run out
                plugin.database.connection.execute(
                    "UPDATE bans SET expires_at = ? WHERE user = 'leechy'", (time.time() - 1,))
                plugin.process_leech_unbans()

        permanent = plugin.PERMANENT_BAN
        self.assertEqual(picked, [1, 2, 3, 4, permanent, permanent])

    def test_changing_a_ban_doesnt_message_again(self):
        plugin = make_plugin(send_message_to_leechers=True)
        plugin.ban_as_leecher("someone", 2)
        plugin.ban_as_leecher("someone", 3)
        self.assertEqual(plugin.messaged, ["someone"])
        self.assertEqual(plugin.database.get("someone", "leecher")["offences"], 3)

    def test_ban_by_hand_overrides_never_ban_and_isnt_counted(self):
        plugin = make_plugin(never_ban=["someone"])
        plugin.ban_as_leecher("someone")
        self.assertEqual(plugin.settings["never_ban"], [])
        self.assertTrue(is_banned(plugin, "someone"))
        self.assertEqual(plugin.database.get_outcome_counts(0), {})

    def test_note_is_kept_apart_from_the_reason(self):
        plugin = make_plugin()
        plugin.ban_as_leecher("alt", 1, "  alt account of\nsomeone  ")
        record = plugin.database.get("alt", "leecher")
        self.assertEqual(record["reason"], "Banned by hand")
        self.assertEqual(record["note"], "alt account of someone")

        # Changing the ban with a new note replaces it, without a note keeps it
        plugin.ban_as_leecher("alt", 3, "came back again")
        self.assertEqual(plugin.database.get("alt", "leecher")["note"], "came back again")
        plugin.ban_as_leecher("alt", 2)
        self.assertEqual(plugin.database.get("alt", "leecher")["note"], "came back again")

    def test_note_on_a_permanent_ban(self):
        plugin = make_plugin()
        plugin.ban_as_leecher("rude", plugin.PERMANENT_BAN, "Because I can")
        record = plugin.database.get("rude", "leecher")
        self.assertTrue(plugin.is_permanently_banned("rude"))
        self.assertEqual(record["reason"], "Banned permanently by hand")
        self.assertEqual(record["note"], "Because I can")

    def test_note_survives_being_caught_again(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        plugin.set_note("leech", "watch this one")
        plugin.unban_users(["leech"])
        plugin.probed_users.pop("leech", None)
        server_stats(plugin, "leech", 300, 10)
        self.assertEqual(plugin.database.get("leech", "leecher")["note"], "watch this one")

    def test_edit_note_and_remove_it(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        self.assertTrue(plugin.set_note("leech", "second account"))
        self.assertEqual(plugin.database.get("leech", "leecher")["note"], "second account")
        self.assertTrue(plugin.set_note("leech", ""))
        self.assertEqual(plugin.database.get("leech", "leecher")["note"], "")
        self.assertFalse(plugin.set_note("nobody", "anything"))

    def test_long_notes_are_cut_short(self):
        plugin = make_plugin()
        plugin.ban_as_leecher("someone", 1, "x" * 1000)
        self.assertEqual(len(plugin.database.get("someone", "leecher")["note"]), plugin.MAX_NOTE_LENGTH)

    def test_notes_saved_in_the_reason_are_moved(self):
        path = tempfile.mktemp(suffix=".db")

        try:
            # A database from the version that put notes in the reason, before the note column
            connection = sqlite3.connect(path)
            connection.executescript(al.BanDatabase.SCHEMA)
            connection.executemany("INSERT INTO bans VALUES (?, 'leecher', ?, 1, NULL, 1, 1, 1)", [
                ("a", "Banned by hand: alt account"), ("b", "Banned permanently by hand: Because I can"),
                ("c", "300 files / 10 folders")])
            # And a reason edited by hand with the old Edit Reason…
            connection.execute("INSERT INTO bans VALUES ('d', 'leecher', 'Bot That Downloads Artwork', 1, NULL, 1, 1, 1)")
            connection.executemany("INSERT INTO events (time, user, category, event, reason) VALUES (?, 'd', 'leecher', ?, ?)", [
                (1, "caught", "0 files / 0 folders"), (2, "caught", "Banned permanently by hand"),
                (3, "reason", "Bot That Downloads Artwork")])
            connection.commit()
            connection.close()

            database = al.BanDatabase(path)
            events = [row[0] for row in database.connection.execute("SELECT event FROM events WHERE user = 'd'")]
            rows = {row["user"]: (row["reason"], row["note"])
                    for row in database.connection.execute("SELECT * FROM bans")}
            database.connection.close()
        finally:
            for suffix in ("", "-wal", "-shm"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)

        self.assertEqual(rows, {"a": ("Banned by hand", "alt account"),
                                "b": ("Banned permanently by hand", "Because I can"),
                                "c": ("300 files / 10 folders", ""),
                                "d": ("Banned permanently by hand", "Bot That Downloads Artwork")})
        self.assertNotIn("reason", events)

    def test_leech_command(self):
        plugin = make_plugin()
        plugin.al_command("leech someone")
        self.assertIn("1st ban (1 hour)", plugin.output_lines[-1])
        plugin.al_command("leech someone")
        self.assertIn("already banned", plugin.output_lines[-1])


def queue_download(plugin, user):
    """The user queues a file; Nicotine+ tells the plugin."""
    plugin.upload_queued_notification(user, "@@share\\song.flac", "/music/song.flac")


def time_out_share_lists(plugin):
    """Make every share list that's being waited for overdue."""
    plugin.size_checks = {user: (started - 10 ** 6, files, folders, kind)
                          for user, (started, files, folders, kind) in plugin.size_checks.items()}
    plugin.process_size_checks()


class SharedSettingsWindowTest(unittest.TestCase):
    """Nicotine+ shows every plugin's settings in one window. After it was used for another
    plugin, banning someone mustn't look for our lists in it."""

    def setUp(self):
        class Dialog:
            def __init__(self, plugin_id):
                self.plugin_id = plugin_id
                self.option_widgets = {}

            def _add_options(self):
                self.option_widgets = {"some_setting": object()}     # another plugin's options

            def on_ok(self):
                pass

        self.Dialog = Dialog
        al.sys.modules["pynicotine.gtkgui.dialogs.pluginsettings"] = types.SimpleNamespace(PluginSettings=Dialog)
        self.addCleanup(al.sys.modules.pop, "pynicotine.gtkgui.dialogs.pluginsettings", None)
        self.plugin = make_plugin()
        self.plugin.internal_name = "anti-leecher-for-nicotine"
        self.addCleanup(self.plugin.remove_settings_menu)

    def stale_form(self, dialog):
        form = al.SettingsForm.__new__(al.SettingsForm)
        form.plugin, form.dialog = self.plugin, dialog
        form.layout = form.settings_check = form.view = form.history = form.stats = None
        form.baseline = {name: list(self.plugin.settings[name]) for name in form.LIVE_LISTS}
        return form

    def test_ban_after_the_window_showed_another_plugin(self):
        self.plugin.install_settings_menu()
        dialog = self.Dialog("anti-leecher-for-nicotine")
        self.plugin.dialog_form = self.stale_form(dialog)

        dialog.plugin_id = "download-checker-for-nicotine"
        dialog._add_options()
        self.assertIsNone(self.plugin.dialog_form, "lets go of the window")

        self.plugin.ban_as_leecher("leechy", note="by hand")
        self.assertIn("leechy", self.plugin.settings["detected_leechers"])

    def test_nicotine_34_dialog_opens(self):
        # Nicotine+ 3.4 calls it plugin_name; plugin_id is gone (GitHub issue #7: AttributeError)
        class Dialog34:
            def __init__(self, plugin_name):
                self.plugin_name = plugin_name
                self.option_widgets = {}
                self.built = 0

            def _add_options(self):
                self.built += 1

            def on_ok(self):
                pass

        al.sys.modules["pynicotine.gtkgui.dialogs.pluginsettings"] = types.SimpleNamespace(PluginSettings=Dialog34)
        self.plugin.install_settings_menu()
        self.assertFalse(self.plugin.menu_failed)

        other = Dialog34("download-checker-for-nicotine")
        other._add_options()                          # no AttributeError
        other.on_ok()
        self.assertEqual(other.built, 1)

    def test_dialog_names_in_both_versions(self):
        old = types.SimpleNamespace(plugin_id="a", plugin_settings={"x": {"type": "bool"}})
        new = types.SimpleNamespace(plugin_name="a", plugin_metasettings={"x": {"type": "bool"}})
        for dialog in (old, new):
            self.assertEqual(al.dialog_plugin(dialog), "a")
            self.assertEqual(list(al.dialog_options(dialog)), ["x"])

    def test_ban_goes_through_if_the_display_fails(self):
        broken = types.SimpleNamespace(refresh=lambda force=False: 1 / 0)
        self.plugin.dialog_form = broken
        self.plugin.ban_as_leecher("leechy")
        self.plugin.ban_as_leecher("second")
        self.assertTrue(self.plugin.database.is_active("leechy", "leecher"))
        self.assertTrue(self.plugin.database.is_active("second", "leecher"))

    def test_lists_missing_from_the_window_are_skipped(self):
        form = self.stale_form(self.Dialog("download-checker-for-nicotine"))
        self.plugin.settings["detected_leechers"].append("leechy")
        form.sync()                                   # no KeyError
        form.refresh(force=True)


class EdgeCaseTest(unittest.TestCase):

    def test_users_are_checked_again_after_24_hours(self):
        plugin = make_plugin()
        queue_download(plugin, "sharer")
        server_stats(plugin, "sharer", 4000, 200)
        share_list(plugin, "sharer", (4000, 200))
        self.assertEqual(plugin.probed_users["sharer"], "okay")

        # Within 24 hours nothing is checked again
        queue_download(plugin, "sharer")
        self.assertEqual(plugin.probed_users["sharer"], "okay")

        # After 24 hours the next download starts a new check, which catches removed shares
        plugin.checked_at["sharer"] -= 24 * 3600
        queue_download(plugin, "sharer")
        self.assertEqual(plugin.probed_users["sharer"], "requesting_stats")
        server_stats(plugin, "sharer", 20, 2)
        self.assertTrue(is_banned(plugin, "sharer"))

    def test_recheck_can_be_turned_off(self):
        plugin = make_plugin(recheck_hours=0)
        queue_download(plugin, "sharer")
        server_stats(plugin, "sharer", 4000, 200)
        share_list(plugin, "sharer", (4000, 200))
        plugin.checked_at["sharer"] -= 1000 * 3600
        queue_download(plugin, "sharer")
        self.assertEqual(plugin.probed_users["sharer"], "okay")

    def test_missing_share_list_is_allowed_by_default(self):
        plugin = make_plugin()
        server_stats(plugin, "silent", 4000, 200)
        time_out_share_lists(plugin)
        self.assertFalse(is_banned(plugin, "silent"))

    def test_missing_share_list_can_be_banned(self):
        plugin = make_plugin(ban_no_share_list=True)
        server_stats(plugin, "silent", 4000, 200)
        time_out_share_lists(plugin)
        self.assertTrue(is_banned(plugin, "silent"))
        record = plugin.database.get("silent", "leecher")
        self.assertIsNotNone(record["expires_at"], "should be a timed ban")

    def test_missing_share_list_never_bans_buddies(self):
        plugin = make_plugin(ban_no_share_list=True)
        server_stats(plugin, "silent", 4000, 200)
        plugin.core.buddies.users["silent"] = object()
        time_out_share_lists(plugin)
        self.assertFalse(is_banned(plugin, "silent"))

    def test_huge_share_list_is_counted_quickly(self):
        plugin = make_plugin()
        server_stats(plugin, "hoarder", 1000000, 20000)
        started = time.perf_counter()
        share_list(plugin, "hoarder", (1000000, 20000))
        seconds = time.perf_counter() - started
        self.assertFalse(is_banned(plugin, "hoarder"))
        self.assertLess(seconds, 2, "counting 1,000,000 files took %.2f seconds" % seconds)


def gtk4_available():
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk
        return Gtk.init_check() if hasattr(Gtk, "init_check") else True
    except (ImportError, ValueError, RuntimeError):
        return False


@unittest.skipUnless(gtk4_available(), "needs GTK 4")
class ChangedMarkTest(unittest.TestCase):

    def test_changed_settings_are_marked(self):
        from gi.repository import Gtk
        plugin = make_plugin(num_folders=30)
        spin = Gtk.SpinButton.new_with_range(0, 1000, 1)
        spin.set_value(30)
        form = types.SimpleNamespace(dialog=types.SimpleNamespace(option_widgets={"num_folders": spin}),
                                     read=lambda name: int(spin.get_value()))
        self.assertIsNone(plugin.changed_mark(form, "num_files"))          # as the default
        self.assertIsNone(plugin.changed_mark(form, "never_ban"))          # a list: not marked
        mark = plugin.changed_mark(form, "num_folders")
        label, button = list(mark)
        self.assertEqual(label.get_label(), "✎ Changed · the default is 50")
        button.emit("clicked")
        self.assertEqual(spin.get_value(), 50)
        self.assertIn("Back to the default (50)", label.get_label())
        self.assertFalse(button.get_visible())


class StatsBarTest(unittest.TestCase):
    """The Statistics bar: drawn without cairo on GTK 4 (Nicotine+ 3.4 on Windows quit with
    "Couldn't find foreign struct converter for 'cairo.Context'")."""

    def view(self, counts):
        view = al.StatsView.__new__(al.StatsView)
        view.counts = [(outcome, label, light, dark, counts.get(outcome, 0))
                       for outcome, label, light, dark in al.StatsView.OUTCOMES]
        view.is_dark = lambda: False
        return view

    def test_segments_share_the_width(self):
        view = self.view({"sharer": 3, "leecher": 1})
        segments = view.bar_segments(402)
        self.assertEqual([(x, width) for x, width, *_rest in segments], [(0.0, 300.0), (302.0, 100.0)])
        self.assertEqual([(start, end) for *_rest, start, end in segments], [(4, 0), (0, 4)], "rounded outer ends")
        self.assertEqual(segments[0][2], "#257de0")
        self.assertEqual([span[2:] for span in view.spans], [("Sharers", 3), ("Leechers", 1)])

    def test_nothing_to_draw(self):
        self.assertEqual(self.view({}).bar_segments(400), [])

    def test_one_result_is_rounded_both_ends(self):
        self.assertEqual(self.view({"bot": 2}).bar_segments(100), [(0.0, 100.0, "#008a17", 4, 4)])

    @unittest.skipUnless(gtk4_available(), "needs GTK 4")
    def test_gtk4_widget_without_cairo(self):
        al.SNAPSHOT_AREA = None
        first = al.snapshot_area(lambda width, height: [])
        al.SNAPSHOT_AREA = None                       # as if the plugin was loaded again
        second = al.snapshot_area(lambda width, height: [])
        self.assertNotEqual(type(first).__gtype__.name, type(second).__gtype__.name)
        self.assertIs(type(al.snapshot_area(lambda width, height: [])), type(second), "one class per load")
        self.assertIn("do_snapshot", type(second).__dict__)


class QuietLogTest(unittest.TestCase):

    def run_day(self, **settings):
        plugin = make_plugin(**settings)
        server_stats(plugin, "sharer", 4000, 200)
        share_list(plugin, "sharer", (4000, 200))
        server_stats(plugin, "leech", 300, 10)
        server_stats(plugin, "fake", 1000, 50)
        share_list(plugin, "fake", (1000, 50))
        return plugin.logs

    def test_quiet_log_keeps_only_bans(self):
        logs = self.run_day(quiet_log=True)
        self.assertFalse(any("sharer" in line for line in logs), logs)
        self.assertTrue(any("leech" in line and "Action" in line for line in logs), logs)
        self.assertTrue(any("fake" in line and "Action" in line for line in logs), logs)

    def test_normal_log_shows_everyone(self):
        logs = self.run_day()
        self.assertTrue(any("sharer" in line for line in logs), logs)


class StatisticsTest(unittest.TestCase):

    def test_outcomes_are_counted(self):
        plugin = make_plugin(sus_double_check=False)
        server_stats(plugin, "sharer", 3000, 150)
        share_list(plugin, "sharer", (3000, 150))
        server_stats(plugin, "leech", 12, 2)
        server_stats(plugin, "fake", 1000, 50)

        self.assertEqual(plugin.database.get_outcome_counts(0),
                         {"sharer": 1, "leecher": 1, "suspicious": 1})


class NowSharingTest(unittest.TestCase):
    """History's Now sharing filter: unbanned users found sharing enough since their last ban."""

    def sharing(self, plugin, user="leech"):
        view = al.HistoryView.__new__(al.HistoryView)
        view.plugin = plugin
        record = next(record for record in plugin.database.get_history() if record["user"] == user)
        return view.sharing_since(record, view.get_status(record))

    def start_sharing(self, plugin, user="leech"):
        time.sleep(0.01)
        plugin.probed_users.pop(user, None)
        server_stats(plugin, user, 4000, 200)
        share_list(plugin, user, (4000, 200))

    def test_leecher_who_started_sharing(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        self.assertIsNone(self.sharing(plugin), "banned now")

        self.start_sharing(plugin)
        self.assertFalse(is_banned(plugin, "leech"))
        self.assertIsNotNone(self.sharing(plugin))

    def test_unbanned_but_not_checked_since(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        plugin.unban_users(["leech"])
        self.assertIsNone(self.sharing(plugin), "sharing isn't known")

    def test_caught_again_after_sharing(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        self.start_sharing(plugin)
        time.sleep(0.01)
        plugin.probed_users.pop("leech", None)
        server_stats(plugin, "leech", 300, 10)
        self.assertIsNone(self.sharing(plugin))

    def test_latest_check_found_too_little_again(self):
        plugin = make_plugin()
        server_stats(plugin, "leech", 300, 10)
        self.start_sharing(plugin)
        time.sleep(0.01)
        plugin.database.save_outcome("leech", "leecher", 300, 10)     # e.g. on the Never ban list now
        self.assertIsNone(self.sharing(plugin))

    def test_without_statistics_the_started_sharing_event_counts(self):
        plugin = make_plugin(record_stats=False)
        server_stats(plugin, "leech", 300, 10)
        self.start_sharing(plugin)
        self.assertIsNotNone(self.sharing(plugin))

    def test_is_a_history_filter(self):
        self.assertIn(("sharing", "Now sharing"), al.Plugin.HISTORY_FILTERS)



class ReasonFilterTest(unittest.TestCase):
    """The Reason dropdown on Detected users and History."""

    def caught(self):
        plugin = make_plugin(ban_downloads_only=True)
        server_stats(plugin, "leech", 300, 10)
        server_stats(plugin, "spoofer", 8000, 300)
        share_list(plugin, "spoofer", (90, 4))
        server_stats(plugin, "private", 2500, 120)
        share_list(plugin, "private", (10, 1), (2490, 119))
        server_stats(plugin, "fake", 1000, 50)
        share_list(plugin, "fake", (1000, 50))
        server_stats(plugin, "dl", 2000, 80)
        named_share_list(plugin, "dl", DownloadsOnlyTest.DOWNLOADS)
        server_stats(plugin, "slsk-bot", 5000, 300)
        return plugin

    def test_each_ban_gets_its_reason(self):
        plugin = self.caught()
        kinds = {record["user"]: plugin.reason_kind(record) for record in plugin.database.get_history()}
        self.assertEqual(kinds, {"leech": "leecher", "spoofer": "spoofed", "private": "private",
                                 "fake": "suspicious", "dl": "folders", "slsk-bot": "bot"})

    def test_other_reasons(self):
        kind = make_plugin().reason_kind
        self.assertEqual(kind({"category": "slow", "reason": "2 KB/s"}), "slow")
        self.assertEqual(kind({"category": "leecher", "reason": "Banned by hand"}), "hand")
        self.assertEqual(kind({"category": "leecher", "reason": "Banned permanently by hand"}), "hand")
        self.assertEqual(kind({"category": "leecher", "reason": "40 files / 2 folders · share list didn't arrive"}),
                         "no_list")
        self.assertEqual(kind({"category": "leecher", "reason": "Downloads folder only: 10 files"}), "folders")
        self.assertEqual(kind({"category": "leecher", "reason": "300 files / 10 folders · under 50 GB"}), "leecher")

    def test_detected_users_filter(self):
        plugin = self.caught()
        view = al.BanListView.__new__(al.BanListView)
        view.plugin, view.ban_filter, view.ban_number = plugin, "all", 0
        everyone = plugin.database.get_active()
        for reason, users in (("all", 6), ("spoofed", ["spoofer"]), ("folders", ["dl"]), ("slow", [])):
            view.reason = reason
            shown = [record["user"] for record in view.get_filtered_records(everyone)]
            self.assertEqual(len(shown) if isinstance(users, int) else shown, users, reason)

    def test_every_choice_has_a_label_and_defaults_to_any(self):
        self.assertEqual(al.Plugin.REASON_FILTERS[0], ("all", "Any"))
        plugin = make_plugin()
        self.assertEqual((plugin.settings["list_reason"], plugin.settings["history_reason"]), ("all", "all"))

class SettingsCheckTest(unittest.TestCase):

    def test_defaults_have_no_problems(self):
        plugin = make_plugin()
        self.assertEqual(plugin.find_setting_problems(dict(plugin.default_settings)), [])

    def test_warns_about_gb_letting_people_through(self):
        plugin = make_plugin()
        values = dict(plugin.default_settings, size_check=True, size_min_gb=2)
        problems = plugin.find_setting_problems(values)
        self.assertEqual(len(problems), 1)
        self.assertIn("2 GB are let through", problems[0])

    def test_warns_when_missing_share_list_option_does_nothing(self):
        plugin = make_plugin()
        values = dict(plugin.default_settings, ban_no_share_list=True)
        self.assertEqual(plugin.find_setting_problems(values), [])

        values["check_all_users"] = False
        self.assertIn("doesn't arrive does nothing", "\n".join(plugin.find_setting_problems(values)))

    def test_warns_about_settings_that_do_nothing(self):
        plugin = make_plugin()
        values = dict(plugin.default_settings, ban_leechers=False, ignore_leechers=False, ban_block_ip=False,
                      check_all_users=False, size_check_upto_files=2000,
                      leech_repeat_lengths="7d, 3 weeks")
        problems = "\n".join(plugin.find_setting_problems(values))
        self.assertIn("only written to the log", problems)
        self.assertIn("does nothing while the GB is 0", problems)
        self.assertIn('"3 weeks"', problems)


class DatabaseLocationTest(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.plugin_folder = os.path.join(self.folder, "plugin")
        self.data_folder = os.path.join(self.folder, "data")
        os.makedirs(self.plugin_folder)
        os.makedirs(self.data_folder)
        shutil.copy(PLUGIN_FILE, self.plugin_folder)

        spec = importlib.util.spec_from_file_location(
            "anti_leecher_copy", os.path.join(self.plugin_folder, "__init__.py"))
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)

        from pynicotine.config import config
        self.config = config
        self.old_data_folder = config.data_folder_path
        config.data_folder_path = self.data_folder

        self.plugin = self.module.Plugin.__new__(self.module.Plugin)
        self.module.Plugin.__init__(self.plugin)
        self.plugin.log = lambda *args: None

    def tearDown(self):
        self.config.data_folder_path = self.old_data_folder
        shutil.rmtree(self.folder)

    def test_new_install_uses_the_data_folder(self):
        self.assertEqual(self.plugin.get_database_path(), os.path.join(self.data_folder, "anti_leecher.db"))

    def test_database_in_the_plugin_folder_is_moved(self):
        old_path = os.path.join(self.plugin_folder, "anti_leecher.db")
        database = self.module.BanDatabase(old_path)
        database.save("someone", "leecher", "test", 1, None)
        database.connection.close()

        path = self.plugin.get_database_path()
        self.assertEqual(path, os.path.join(self.data_folder, "anti_leecher.db"))
        self.assertFalse(os.path.exists(old_path))

        connection = sqlite3.connect(path)
        self.assertEqual(connection.execute("SELECT user FROM bans").fetchall(), [("someone",)])
        connection.close()



class FreeFoldersTest(unittest.TestCase):

    def test_free_folder_downloads_start_no_check(self):
        plugin = make_plugin(free_folders=["Books"])
        plugin.upload_queued_notification("reader", "Books\\Author\\guide.pdf", "/data/books/Author/guide.pdf")
        self.assertNotIn("reader", plugin.probed_users)

        # Then they ask for music, which is checked as usual
        plugin.upload_queued_notification("reader", "Music\\Album\\song.flac", "/data/music/Album/song.flac")
        self.assertEqual(plugin.probed_users["reader"], "requesting_stats")

    def test_matching_share_names_and_full_paths(self):
        plugin = make_plugin(free_folders=[" books/ ", "/data/comics", "C:\\Papers", ""])
        free = plugin.is_free_file

        self.assertTrue(free("Books\\guide.pdf", "/data/books/guide.pdf"))
        self.assertTrue(free("BOOKS\\a\\b.pdf", "/x/b.pdf"))
        self.assertTrue(free("Comics\\x.cbz", "/data/comics/x.cbz"))
        self.assertTrue(free("Papers\\x.pdf", "c:\\papers\\x.pdf"))
        self.assertFalse(free("Bookshelf\\guide.pdf", "/data/bookshelf/guide.pdf"))
        self.assertFalse(free("Music\\song.flac", "/data/music/song.flac"))
        self.assertFalse(free("Comics\\x.cbz", "/data/comics2/x.cbz"))
        # A share name never matches the path on this computer, and the other way round
        self.assertFalse(free("Stuff\\x.pdf", "/data/books/x.pdf"))
        self.assertFalse(free("data\\comics\\x.cbz", "/elsewhere/x.cbz"))

    def test_exceptions_inside_free_folders(self):
        plugin = make_plugin(free_folders=["PDF", "!PDF/Private", "PDF/Private/Manuals", "!/shared/Music/x"])
        free = plugin.is_free_file

        self.assertTrue(free("PDF\\a.pdf", "/shared/PDF/a.pdf"))
        self.assertTrue(free("PDF\\Public\\a.pdf", "/shared/PDF/Public/a.pdf"))
        self.assertFalse(free("PDF\\Private\\a.pdf", "/shared/PDF/Private/a.pdf"))
        self.assertFalse(free("PDF\\Private\\Deep\\a.pdf", "/shared/PDF/Private/Deep/a.pdf"))
        self.assertTrue(free("PDF\\Private\\Manuals\\a.pdf", "/shared/PDF/Private/Manuals/a.pdf"))
        # An exception alone frees nothing
        self.assertFalse(free("Music\\y.flac", "/shared/Music/y.flac"))
        # Same folder named both ways: the exception wins
        self.assertFalse(plugin.is_free_file("PDF\\a.pdf", "/shared/PDF/a.pdf", ["PDF", "!/shared/PDF"]))

    def test_ticking_folders_in_the_tree(self):
        plugin = make_plugin()
        tick = plugin.set_folder_free

        entries = tick([], "PDF", "/shared/PDF", True)
        self.assertEqual(entries, ["PDF"])
        entries = tick(entries, "PDF/Private", "/shared/PDF/Private", False)
        self.assertEqual(entries, ["PDF", "!PDF/Private"])
        entries = tick(entries, "PDF/Private/Manuals", "/shared/PDF/Private/Manuals", True)
        self.assertEqual(entries, ["PDF", "!PDF/Private", "PDF/Private/Manuals"])
        # Ticking Private again frees all of it, so the entries inside go
        self.assertEqual(tick(entries, "PDF/Private", "/shared/PDF/Private", True), ["PDF"])
        # Unticking PDF clears everything in it
        self.assertEqual(tick(entries, "PDF", "/shared/PDF", False), [])
        # Typed entries by full path, and other folders, are handled too
        self.assertEqual(tick(["/shared/PDF", "Music"], "PDF", "/shared/PDF", False), ["Music"])
        self.assertEqual(tick(["/shared"], "PDF/Old", "/shared/PDF/Old", False), ["/shared", "!PDF/Old"])
        # Already the way it should be: nothing added
        self.assertEqual(tick(["PDF"], "PDF/Sub", "/shared/PDF/Sub", True), ["PDF"])
        self.assertEqual(tick([], "Music", "/shared/Music", False), [])

    def test_free_check_with_exception_on_upload(self):
        plugin = make_plugin(free_folders=["PDF", "!PDF/Private"])
        plugin.upload_queued_notification("a", "PDF\\Public\\x.pdf", "/shared/PDF/Public/x.pdf")
        self.assertNotIn("a", plugin.probed_users)
        plugin.upload_queued_notification("a", "PDF\\Private\\x.pdf", "/shared/PDF/Private/x.pdf")
        self.assertEqual(plugin.probed_users["a"], "requesting_stats")

    def test_public_shares_come_from_nicotine(self):
        plugin = make_plugin()
        plugin.core.shares = types.SimpleNamespace(get_shared_folders=lambda: (
            [("PDF", "/shared/PDF"), ("Music", "/shared/Music")], [("Buddies", "/shared/Buddies")], []))
        self.assertEqual(plugin.get_public_shares(), [("PDF", "/shared/PDF"), ("Music", "/shared/Music")])

    def test_off_by_default_and_kept_on_reset(self):
        plugin = make_plugin()
        self.assertEqual(plugin.settings["free_folders"], [])
        self.assertFalse(plugin.is_free_file("Books\\guide.pdf", "/data/books/guide.pdf"))
        self.assertIn("free_folders", plugin.KEPT_ON_RESET)
        self.assertIn("free_folders", dict(plugin.EXPORTED_LISTS))


class ShareCountsTest(unittest.TestCase):

    def test_everyone_but_sharers_grouped_by_result(self):
        plugin = make_plugin()
        database = plugin.database

        for user, outcome, files, folders in (
                ("s1", "sharer", 4000, 200), ("l1", "leecher", 0, 0), ("l2", "leecher", 0, 0),
                ("l3", "leecher", 300, 10), ("f1", "suspicious", 1000, 50), ("b1", "bot", 12, 3)):
            database.save_outcome(user, outcome, files, folders)

        view = al.StatsView.__new__(al.StatsView)
        view.plugin = plugin
        self.assertEqual(view.share_counts_markup(0),
                         "<span foreground=\"#f47230\"><b>Leechers</b></span>\n0 files\t0 folders\t2 users\n300 files\t10 folders\t1 user\n\n"
                         "<span foreground=\"#ee7fac\"><b>Suspicious shares</b></span>\n1000 files\t50 folders\t1 user\n\n"
                         "<span foreground=\"#008a17\"><b>Bots</b></span>\n12 files\t3 folders\t1 user")

        database.clear_outcomes()
        self.assertEqual(view.share_counts_markup(0), "None yet.")


    def view(self, plugin, times):
        view = al.StatsView.__new__(al.StatsView)
        view.plugin = plugin
        view.times = times
        return view

    def test_only_share_counts_seen_so_many_times_or_more(self):
        plugin = make_plugin()
        database = plugin.database

        # 0/0 four times, 12/3 twice, 300/10 once (leechers); 5/1 twice (bots)
        for number, (outcome, files, folders) in enumerate((
                ("leecher", 0, 0), ("leecher", 0, 0), ("leecher", 0, 0), ("leecher", 0, 0), ("leecher", 12, 3),
                ("leecher", 12, 3), ("leecher", 300, 10), ("bot", 5, 1), ("bot", 5, 1), ("sharer", 4000, 200))):
            database.save_outcome("user%d" % number, outcome, files, folders)

        self.assertEqual(self.view(plugin, 2).share_counts_markup(0),
                         "<span foreground=\"#f47230\"><b>Leechers</b></span>\n0 files\t0 folders\t4 users\n12 files\t3 folders\t2 users\n\n"
                         "<span foreground=\"#008a17\"><b>Bots</b></span>\n5 files\t1 folders\t2 users")
        self.assertEqual(self.view(plugin, 4).share_counts_markup(0),
                         "<span foreground=\"#f47230\"><b>Leechers</b></span>\n0 files\t0 folders\t4 users")
        self.assertEqual(self.view(plugin, 5).share_counts_markup(0), "None seen 5+ times.")
        self.assertEqual(self.view(plugin, 1).share_counts_markup(0).count("files\t"), 4, "All shows everything")

    def test_ten_or_more_and_long_lists(self):
        plugin = make_plugin()
        database = plugin.database

        for number in range(12):
            database.save_outcome("same%d" % number, "leecher", 7, 1)

        for pattern in range(30):
            for copy in range(2):
                database.save_outcome("twice%d-%d" % (pattern, copy), "leecher", 100 + pattern, 5)

        self.assertEqual(self.view(plugin, 10).share_counts_markup(0),
                         "<span foreground=\"#f47230\"><b>Leechers</b></span>\n7 files\t1 folders\t12 users")

        twice = self.view(plugin, 2).share_counts_markup(0)
        self.assertEqual(twice.count("files\t"), 25)
        self.assertTrue(twice.endswith("<i>…and 6 more</i>"))
        self.assertEqual(self.view(plugin, 1).share_counts_markup(0).count("files\t"), 10, "All is as before")

    def test_default_is_two_or_more_kept_and_exported(self):
        self.assertEqual(make_plugin().settings["stats_min_times"], 2)
        self.assertIn("stats_min_times", al.Plugin.HIDDEN_EXPORTED)
        self.assertEqual([label for _number, label in al.StatsView.TIMES][:3],
                         ["All", "Seen 2+ times", "Seen 3+ times"])
        self.assertEqual(al.StatsView.TIMES[-1], (10, "Seen 10+ times"))

if __name__ == "__main__":
    unittest.main(verbosity=2, warnings="ignore")


class IpBlocksTest(unittest.TestCase):

    def test_list_of_ip_blocks(self):
        plugin = make_plugin()
        plugin.config = types.SimpleNamespace(sections={"server": {"ipblocklist": {
            "1.2.3.4": "leecher", "5.6.7.8": "someone", "9.9.9.9": "gone"}}})
        plugin.ban_as_leecher("leecher")
        plugin.ban_as_leecher("gone")
        plugin.database.connection.execute("UPDATE bans SET active = 0 WHERE user = 'gone'")

        self.assertTrue(plugin.al_command("ips"))
        text = "\n".join(plugin.output_lines)
        self.assertIn("IP blocks: 3 · 2 by Anti-Leecher · 1 ended but still blocked", text)
        self.assertIn("1.2.3.4  leecher  🚫", text)
        self.assertIn("5.6.7.8  someone  blocked by you (not Anti-Leecher)", text)
        self.assertIn("9.9.9.9  gone  ⚠️", text)

        plugin.output_lines.clear()
        plugin.al_command("ips 5.6")
        self.assertEqual(len(plugin.output_lines), 2)


@unittest.skipUnless(al.__dict__.get("Gtk") or True, "")
class IpBlocksViewTest(unittest.TestCase):

    def test_view(self):
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk
            if not Gtk.init_check():
                raise ImportError
        except (ImportError, ValueError):
            self.skipTest("needs GTK 4 and a display")

        plugin = make_plugin()
        plugin.config = types.SimpleNamespace(sections={"server": {"ipblocklist": {
            "1.2.3.4": "leecher", "5.6.7.8": "someone"}}})
        plugin.ban_as_leecher("leecher")
        view = al.IpBlocksView(plugin, None, None)
        self.assertEqual([key[:2] for key in view.keys], [("leecher", "1.2.3.4"), ("someone", "5.6.7.8")])
        view.on_kind(types.SimpleNamespace(get_active_id=lambda: "yours"))
        self.assertEqual([key[1] for key in view.keys], ["5.6.7.8"])
        view.list_box.select_row(view.list_box.get_row_at_index(0))
        view.on_unblock_selected()
        self.assertEqual(plugin.core.network_filter.unblocked_ips, ["5.6.7.8"])


class ColourTest(unittest.TestCase):
    def test_status_and_reason_colours(self):
        for text, style in (("Permanently banned", "banned"), ("Banned now", "banned"),
                            ("Unban at 14:00 (2h left)", "timed"), ("Banned until Mon", "timed"),
                            ("Paused (ban timer is off)", "grey"), ("Unbanned 2 days ago · by hand", "free"),
                            ("Not banned", "free"), ("🚫 leecher: shares nothing, until Mon", "banned"),
                            ("⚠️ Anti-Leecher's ban has ended, but the IP is still blocked", "grey"),
                            ("blocked by you (not Anti-Leecher)", "banned"), ("", None)):
            self.assertEqual(al.status_style(text), style, text)

        for text, style in (("Shares nothing", "leecher"), ("Mostly private folders", "private"),
                            ("Spoofed share size", "spoofed"), ("Too slow", "slow"), ("", None)):
            self.assertEqual(al.reason_style(text), style, text)


class BansFileTest(unittest.TestCase):
    def test_export_and_import_bans(self):
        import tempfile
        source = make_plugin()
        source.database.save("alice", "leecher", "Shares nothing", 2, time.time() + 3600)
        source.database.set_note("alice", "leecher", "alt of bob")
        source.database.save("carol", "leecher", "Too few files", 1, time.time() - 120)    # ended
        source.database.save("dave", "slow", "Too slow", 1, None)
        path = os.path.join(tempfile.mkdtemp(), "bans.csv")
        self.assertEqual(source.export_bans(path), 3)

        with open(path) as file_handle:
            self.assertEqual(file_handle.readline().strip(), "user,kind,reason,ban number,ends,permanent,note")

        target = make_plugin()
        target.settings["never_ban"] = ["dave"]
        self.assertEqual(target.import_bans(path), (1, 2))        # carol ended, dave never banned
        record = target.database.get("alice", "leecher")
        self.assertTrue(record["active"])
        self.assertEqual((record["reason"], record["offences"], record["note"]), ("Shares nothing", 2, "alt of bob"))
        self.assertEqual(target.import_bans(path), (0, 3))        # again: alice is banned already

        # Replace: whoever isn't in the file is unbanned
        target.database.save("erin", "leecher", "Shares nothing", 1, None)
        target.settings["bans_import_mode"] = "Replace"
        target.import_bans(path)
        self.assertFalse(target.database.is_active("erin", "leecher"))
        self.assertTrue(target.database.is_active("alice", "leecher"))

        with open(path, "w") as file_handle:
            file_handle.write("name,why\nx,y\n")

        with self.assertRaises(ValueError):
            target.import_bans(path)

    def test_trader_list(self):
        plugin = make_plugin()
        self.assertEqual(plugin.settings["traders"], [])                  # empty to start with
        plugin.add_trader("beatner")
        record = plugin.database.get("beatner", "leecher")
        self.assertTrue(record["active"])
        self.assertIsNone(record["expires_at"])                            # while on the list
        self.assertEqual(record["reason"], plugin.TRADER_REASON)
        self.assertEqual(al.reason_style(record["reason"]), "trader")

        plugin.settings["traders"] = []                                    # taken off: unbanned
        plugin.process_traders()
        self.assertFalse(plugin.database.is_active("beatner", "leecher"))

    def test_trader_reason_in_a_file_puts_them_on_the_list(self):
        import tempfile
        path = os.path.join(tempfile.mkdtemp(), "bans.csv")

        with open(path, "w") as file_handle:
            file_handle.write("user,reason\n# A note line, with commas, skipped\nswapper,Trader\n")

        plugin = make_plugin()
        self.assertEqual(plugin.import_bans(path), (1, 0))
        self.assertIn("swapper", plugin.settings["traders"])


class TradersSectionTest(unittest.TestCase):
    def test_add_note_remove_and_export(self):
        import tempfile
        plugin = make_plugin()
        plugin.add_trader("beatner")
        plugin.add_trader("swapper", "offered trades in chat")
        self.assertEqual(plugin.trader_rows(), [{"user": "beatner", "note": ""},
                                                {"user": "swapper", "note": "offered trades in chat"}])
        plugin.set_trader_note("beatner", "shares nothing, trades only")
        plugin.database.save("leech", "leecher", "Shares nothing", 1, None)          # permanent, not a trader
        plugin.database.save("brief", "leecher", "Shares nothing", 1, time.time() + 60)

        folder = tempfile.mkdtemp()
        traders = os.path.join(folder, "traders.csv")
        self.assertEqual(plugin.export_bans(traders, "traders"), 2)
        self.assertEqual(plugin.export_bans(os.path.join(folder, "permanent.csv"), "permanent"), 1)
        self.assertEqual(plugin.export_bans(os.path.join(folder, "all.csv")), 4)

        with open(traders) as file_handle:
            self.assertIn("shares nothing, trades only", file_handle.read())

        plugin.remove_trader("swapper")
        self.assertFalse(plugin.database.is_active("swapper", "leecher"))
        self.assertEqual([row["user"] for row in plugin.trader_rows()], ["beatner"])

    def test_traders_page(self):
        plugin = make_plugin()
        plugin.add_trader("beatner")
        view = al.TradersView(plugin, None)
        view.user_entry.set_text("swapper")
        view.note_entry.set_text("trades only")
        view.on_add()
        view.refresh(force=True)
        self.assertEqual(len(list(view.list_box)), 2)               # beatner and swapper
        self.assertEqual(plugin.database.get("swapper", "leecher")["note"], "trades only")

        # Typing a note keeps its box: the list isn't redrawn
        row = list(view.list_box)[1]
        note = row.get_child().get_first_child().get_next_sibling()
        view.NOTE_SAVE_DELAY = 1
        note.set_text("offered trades")
        context = bw_main_context = __import__("gi.repository.GLib", fromlist=["GLib"]).MainContext.default()
        deadline = time.time() + 2

        while plugin.database.get("swapper", "leecher")["note"] != "offered trades" and time.time() < deadline:
            context.iteration(False)

        view.refresh(force=True)
        self.assertIs(list(view.list_box)[1], row)
        self.assertEqual(plugin.database.get("swapper", "leecher")["note"], "offered trades")
