# Changes

## 29 December 2026

- No community ban list after all: the list file and its submission form are gone. Export Bans… and Import Bans… are still there for sharing with a friend.
- `/al help` lists the commands.
- Shows as "Anti-Leecher" in Nicotine+'s plugin list and log (it was "Anti-Leecher for Nicotine"). Your settings are kept.
- The log lines are tidier (Nicotine+ already puts the plugin's name at the start of each line).
- The README is reordered: Setup, then the tab, Commands, Settings, Where your data is kept, Compatibility, Tests, Licence.
- Settings you changed are marked: under each number, switch or choice that isn't the default, "✎ Changed · the default is …" and a ↺ Default button that puts it back in the window (saved with the rest). Lists and text (artists, tokens, addresses) aren't marked.
- Can say how many are banned to another plugin that asks (status_lines()), e.g. a Telegram bot's /status. Anti-Leecher itself needs no other plugin.
- The History list opens faster: a database index for one user's events (on a real database, its look-up went from 116 ms to 2 ms; /al why is quicker too).

## 27 December 2026

- Lines starting with # in a bans file are notes, skipped on import.
- Traders page: typing a note works smoothly (the list no longer redraws under you; the note saves when you pause).
- Traders page (sidebar): add people who trade but don't share by hand, each with a note you can change; Remove unbans them. Export Traders… saves only them.
- ⋯ More → Export Permanent Bans…: only bans with no end date (not traders).
- ⋯ More → Export Bans… / Import Bans…: a CSV file (user, kind, reason, ban number, ends, permanent, note), for a spreadsheet, a backup or to trade. Lists page: "Importing bans": Add to my bans, or Replace.
- Trader List: people who trade files but don't share them, banned with the reason "Trader" while they're on it; take someone off to unban them. A "Trader" reason in an imported file adds them to it.
- Lists: each user's status and name are coloured (red banned, amber banned for a while, green unbanned or sharing, grey paused or ended), and why they were caught in the Statistics page's colours.
- Sidebar: Detected users, History and IP Blocks show how many they hold.
- Detected users: Unban All, Export and Import Settings, Reset Statistics and Reset Settings to Defaults are in one ⋯ More menu.
- Shortcuts: Ctrl+F search, Ctrl+B ban a user, Delete unbans (or unblocks) the selected after asking.
- Statistics: the share counts line up in columns, each result's heading in its colour.
- The settings window opens as big as the screen allows, like the tab.
- The empty strip at the top of the tab is gone: the tab starts right at the top.
- The tab's "Anti-Leecher" title at the top left is gone (the tab's name already says it).

## 24 December 2026

- Shared helper code synced (one word of a comment; no change in what it does).

## 20 December 2026

**New**
- **Ban users who share only their downloads folder** (Share checks page, Advanced; off by default). When someone's share list is checked, Anti-Leecher looks at where their public files are. If at least 90% (you choose) are in a downloads folder, such as `Downloads` or `Soulseek Downloads\complete`, they're banned like a leecher, with the usual timed bans. The folder names can be changed. Buddies and the Never ban list are safe, and browsing someone never bans them.
- **History: Folder structure** filter, showing the users banned by that check.
- **The downloads folder check is now "Folder structure"**, and its list takes regular expressions: start an entry with `re:` (e.g. `re:^soulseek downloads/(in)?complete/`). Plain names work as before. Invalid patterns, and ones that match every folder, are skipped with a note in the settings. The list is in Export and import.
- **Reason filter on Detected users and History:** a dropdown next to Ban that shows only users caught for one reason: Leecher, Mostly private, Spoofed, Suspicious shares, Folder structure, No share list (it didn't arrive in time), Bot, By hand, or Slow user. It's remembered after a restart.

## 18 December 2026

**Fixed**
- **Checking a share list crashed Nicotine+ 3.4**: `'SharedFileListResponse' object has no attribute 'list'`. Nicotine+ 3.4 renamed the parts of a share list (`list` is now `public_folders`, `privatelist` is now `private_folders`) and each file in it is now an object instead of a tuple. Both are read now.
- **Dialogs crashed Nicotine+ 3.4** (Note, Ban a User, Unban All, Reset Statistics, Free Folders, Reset to Defaults, messages, Import and Export): 3.4's dialogs and file choosers take the application instead of the window. The plugin now checks which one each dialog expects.
- **The right-click menu in the Anti-Leecher tab failed on Nicotine+ 3.4**, which looks up its plugin submenu under a different name than it adds it with. The ban and ignore items are set before that point, so the menu now carries on.

**Added**
- More checks when you apply settings, so typos don't silently change what the plugin does:
  - a ban timer that isn't a number (e.g. "2h"), which made every timed ban permanent;
  - "Measure their average speed over" at 0 or less, which turned the slow user check off;
  - a queued size or "Unban them after" for slow users that isn't a number;
  - suspicious share patterns that aren't written as files/folders, e.g. 1500/75;
  - bot name patterns that aren't valid regular expressions.
- **Opening the plugin's settings crashed on Nicotine+ 3.4** ([#7](https://github.com/Blavkentropy1/Anti-Leecher-for-Nicotine/issues/7)): `AttributeError: 'PluginSettings' object has no attribute 'plugin_id'`. Nicotine+ 3.4 renamed parts of its plugin settings window (`plugin_id` is now `plugin_name`, `plugin_settings` is now `plugin_metasettings`, and the options sit inside a group box). The plugin now works with both names, so it runs on 3.3 and 3.4. If the side menu still can't be built on a later version, the settings fall back to Nicotine+'s normal list instead of crashing.
- **Opening the Statistics page closed Nicotine+ 3.4 on Windows** with "Couldn't find foreign struct converter for 'cairo.Context'". The Windows build of Nicotine+ can't hand cairo drawing contexts to plugins. With GTK 4, the results bar and the colored squares beside the figures are now drawn with GTK's own drawing (snapshots), which doesn't use cairo. They look the same as before. GTK 3 still uses cairo.

## 17 December 2026

**Fixed**
- **Banned users could be unbanned by the server's numbers straight after a ban.** After a ban, any new share counts from the Soulseek server that met your minimums counted as "now meets requirements", and the plugin unbanned the user, often in the same second. The server's numbers are the ones a spoofer fakes, and they include locked (buddy-only) files, so spoofers and users who share almost everything privately were let straight back in.

  Example: a user was banned for showing 32,843 files / 46 folders when their share list had 112. Two milliseconds later the server's 32,843 "met requirements" and they were unbanned. Their IP stayed blocked, because the IP address only arrived after the unban.

  Now, when a banned user's server numbers meet your minimums, the plugin downloads their share list instead, and only their **public** files count:
  - Enough public files: they're unbanned, unignored and their IP unblocked, as before.
  - Still too few, spoofed, or mostly locked: they stay banned.
  - Their share list never arrives (offline or firewalled): they stay banned.

  Bans you make by hand were never affected.
