## What is this?

A **personal plugin** for [Nicotine+](https://github.com/Nicotine-Plus/nicotine-plus).
When someone queues a download from you, it checks how much they share. If it's not enough, it acts:

- **Leechers get banned and ignored.** You set the minimum number of shared files and folders.
- **Timed bans (optional).** Ban leechers for a few hours instead of forever. When the time is up they're unbanned, and checked again the next time they queue something.
- **Longer bans for repeat offenders (optional).** Each time they're caught again the ban gets longer, up to a permanent one. The count starts over once they share enough.
- **IP blocking (optional).** Blocks the leecher's IP too. If the IP isn't known yet, it's looked up from the server automatically.
- **Warning message (optional).** Send leechers a private message telling them to start sharing, or don't.
- **Suspicious share detector.** Catches users sharing "fake" amounts often used to get past share limits:
  - Exact patterns: `1000 files / 50 folders` is built in, and you can add your own.
  - **Divisible by 25 (optional).** File and folder counts both divisible by 25, like `150/25` or `1000/100`.
  - **More folders than files (optional).**
- **Ban circumvention (optional).** Bots that tweak their counts right after being flagged (e.g. +1 file) to look legit stay banned.
- **Bot usernames (optional).** Ban users whose name starts with a prefix you list (e.g. `optbatch`, `musicpilot`, `slsk_`) or matches a pattern you add, plus an optional rule for 13-character names starting with `u`. Bots stay banned even if they share enough.
- **Minimum download speed (optional).** Ban, ignore or message users who download from you too slowly. Can be limited to users with enough queued downloads, can skip buddies, and can lift the ban after a set time.
- **0-file users get a second look.** SoulseekQt only reports share counts to the server once at startup, so users who show 0 files are double-checked by asking their client directly before anything happens.
- **Auto-unban.** If a detected leecher starts sharing enough, they're unbanned and unignored automatically. Bans you made by hand are never touched.
- **Buddies are always safe.** Users on your buddy list are never flagged.
- **Never ban list.** For people you trust but don't want as buddies.
- **Its own tab in Nicotine+.** See who's banned and why, with a live countdown to each unban, and change every setting without opening Preferences.
- **History.** A searchable log of everyone the plugin has caught, which files they wanted, and when and why they were unbanned.
- **Right-click menu and chat commands.** Browse, message, unban or never-ban someone straight from the list, or type `/al why username` in any chat.
- **Export and import** your Never ban list, bot names and patterns, to move them to another computer or share them.

All the optional detectors, timed bans and the speed check start **off**, so nothing new happens until you turn it on.

## Why?

Because this is **Soulseek, not Soul-take**.
If you're here just to download and not contribute, go use Spotify or rip YouTube.

## Installation

1. Copy the `Anti-Leecher-for-Nicotine` folder into your Nicotine+ plugins folder:
   - **Linux / macOS:** `~/.local/share/nicotine/plugins/`
   - **Windows:** `%AppData%\nicotine\plugins\`
2. In Nicotine+, go to **Preferences → Plugins** and enable **Anti-Leecher for Nicotine**.
3. Open the new **Anti-Leecher** tab (last in the row of tabs), go to **General**, set your minimum files/folders and click **Apply**.
4. Done.

Keep the folder name free of spaces. Nicotine+ can't save the plugin's settings otherwise, and the plugin warns you in the log if that happens.

**Updating:** replace `__init__.py` and `PLUGININFO` in the plugin folder, then turn the plugin off and on again in **Preferences → Plugins** (or restart Nicotine+). Your settings, bans and history are kept.

> **Don't delete the whole folder when updating.** Your ban timers, history and statistics are in `anti_leecher.db` (and the `-wal` / `-shm` files next to it) in the same folder.

> **Keep `anti_leecher.db` private.** It contains other people's usernames, and the names of the files they tried to download from you, which shows your own folder names.

> Don't run this alongside AL++ or another copy of Anti-Leecher. They'd act on the same users and undo each other's work.

## The Anti-Leecher tab

The plugin adds an **Anti-Leecher** tab to the main window. Drag it to wherever you like among the other tabs; it stays there after a restart. The menu on the left switches between the lists and the settings.

### Detected users

<img width="1100" height="700" alt="detected-users" src="https://github.com/user-attachments/assets/81b30798-8e0e-42f8-94c1-3f4459bbcde9" />

Everyone the plugin has banned right now, with the reason, how many times they've been caught, the files they wanted, and when they'll be unbanned. The countdowns update live.

| Control | What it does |
|---|---|
| Counter at the top | How many users are banned right now, and how many have been caught in total. Below it: caught today, how many started sharing afterwards, and slow users. |
| Search | Filter by name, reason or file name. |
| All / Timer / Permanent | Show everyone, only bans with a timer, or only permanent bans. |
| Unban Selected | Unban the selected users straight away. |
| Unban All… | Unban everyone the filter shows, after asking first. While you're searching it becomes **Unban All Shown…** and only unbans the users that match. Bans you made by hand are kept. |

Selecting works like other apps: **click** selects one user, **Shift-click** selects a range, **Ctrl-click** adds or removes one, and **Ctrl+A** selects everyone.

**Hover** over a user to see every file they tried to download (up to the 50 most recent).

### History

<img width="1100" height="700" alt="history" src="https://github.com/user-attachments/assets/6dcf4f20-39bd-44ad-97e3-9c2524dc939e" />


Everyone in the plugin's database, most recent first: whether they're a leecher or a slow user, how often they were caught and why, whether they're still banned, and when and why they were unbanned (timer ran out, unbanned by hand, started sharing, never ban list). **Hover** over a user for their full timeline and file list.

The search finds names, reasons, unban reasons and file names. Users disappear from the history once they're forgotten (see **Forget users…** under [Ban timer](#ban-timer)).

Users unbanned before the History page was added show when they were unbanned, but not why.

### Right-click menu

Right-click anyone on **Detected users** or **History** for Nicotine+'s usual user menu (view profile, send message, browse files, add buddy, ban/ignore, show IP), plus:

| Item | What it does |
|---|---|
| Unban | Lift the plugin's ban. |
| Add to Never Ban List | Lift the ban and never check this user again. |

If you right-click a user who's part of a selection, these act on everyone selected.

### Changing settings

The other pages in the menu hold the settings (see [Settings](#settings) below). Change what you like, then click **Apply** at the bottom; **Undo** puts back the last saved settings. "Not applied yet" shows when you have changes that aren't saved. They're kept if you switch to another tab and come back.

Bans and unbans that happen while you're editing aren't undone when you click **Apply**.

**Edit list** has the plain list of detected leechers. Remove names and click **Apply** to unban them.

### Hiding the tab

Turn off **Show the Anti-Leecher tab in the main window** on the **General** page and click **Apply**. The settings are still in **Preferences → Plugins → Anti-Leecher for Nicotine → Settings**, which has the same pages (with **Detected users** and **History** at the end). Turn the option back on there to get the tab back.

## Chat commands

Type these in any chat room or private chat. In a private chat you can leave out the username to mean the person you're talking to.

| Command | What it does |
|---|---|
| `/al status` | How many users are banned now (with a timer and permanent), and the statistics. |
| `/al why username` | Why they were caught, how often, whether they're still banned, and the files they wanted. |
| `/al unban username` | Lift the plugin's ban. |
| `/al never username` | Add them to the Never ban list, which also lifts their ban. |

`/antileecher` works too, and the commands are listed in `/help`. The replies are only shown to you.

## Settings

If a Nicotine+ update ever breaks the menu, the settings fall back to one long list in **Preferences → Plugins** with the same options.

### General

<img width="1100" height="700" alt="general" src="https://github.com/user-attachments/assets/a9dad129-9752-4f61-9cbb-88b274918169" />


| Setting | What it does |
|---|---|
| Minimum shared files / folders | Users below either number are treated as leechers. |
| Ban leechers | Ban detected leechers. |
| Ignore leechers | Ignore detected leechers. |
| Block leecher IP | Also block their IP address. |
| Automatically unban/unignore… | Lift the plugin's ban/ignore when a detected leecher starts sharing enough. |
| Show which files detected users tried to download | Remember the files caught users queued and show them in the lists. Only users who get caught are remembered. Turning this off hides the files and stops recording new ones; files already saved are deleted with the user (see **Forget users…**). |
| Show the Anti-Leecher tab in the main window | See [Hiding the tab](#hiding-the-tab). |
| Export… / Import… | See [Export and import](#export-and-import). |

### Ban timer

<img width="1100" height="700" alt="ban-timer" src="https://github.com/user-attachments/assets/08364088-91fa-41f8-91e1-a13f8ad71c7a" />


| Setting | What it does |
|---|---|
| Only ban/ignore leechers for a set amount of time | Turns timed bans on. Suspicious users and bots are still banned permanently. |
| Leecher ban length + Time unit | How long the first ban lasts. |
| Longer bans for repeat offenders | Use the lengths below when someone is caught again. Needs timed bans to be on. |
| 2nd, 3rd, 4th… ban | Ban lengths separated by commas, using `m`, `h`, `d`, `w` or `permanent`. The last one is used for every ban after that. |
| Forget users who haven't been banned for this many days | Once a day, deletes users from the database whose last ban ended this long ago (default 90, `0` = never), including their history and files. Their repeat offender count starts over. Anyone still banned is kept, and the total statistics don't change. |

With a ban length of 6 hours and the default `24h, 7d, permanent`:

| Caught | Ban |
|---|---|
| 1st time | 6 hours |
| 2nd time | 24 hours |
| 3rd time | 7 days |
| 4th time | Permanent |

The count goes back to zero when the user shares enough, when you unban them, when you add them to the never ban list, or when they're forgotten after the number of days set above. New lengths apply from the next ban, not to timers already running.

### Never ban

| Setting | What it does |
|---|---|
| Never ban these users | These users skip every check, including the speed check. Adding someone lifts any ban the plugin gave them. |
| Add users to this list when you remove them from the detected leechers list | Also applies to **Unban Selected**, **Unban** in the right-click menu and `/al unban`, but not to **Unban All**. |

### Message

| Setting | What it does |
|---|---|
| Send PM to leechers | Send the message below when a leecher is detected. |
| Open chat tabs when sending private messages | Opens a chat tab for each message sent. |
| Private chat message | Message sent to leechers. Each line is sent separately; `%files%` and `%folders%` are replaced with your minimums. |

### Suspicious shares

<img width="1100" height="700" alt="suspicious-shares" src="https://github.com/user-attachments/assets/5e12fd21-80c6-4978-96a0-450c978ecd34" />


| Setting | What it does |
|---|---|
| Detect suspicious sharing patterns | Turns the suspicious share detector on or off. The options below it only work when this is on. |
| 1000 files / 50 folders | Built-in suspicious pattern. |
| File AND folder counts both divisible by 25 | Flags round counts like `150/25` or `1000/100`. |
| More folders than files | Flags users with more folders than files. |
| Keep suspicious users banned if they change their counts… | Ban circumvention: a flagged user who changes their counts soon after stays banned. |
| Ban circumvention window | How many seconds after being flagged a count change counts as circumvention (default 10). |
| Custom suspicious patterns | Add your own, one per entry, as `files/folders` (e.g. `1500/75`). Exact matches only. |

### Bots

<img width="1100" height="700" alt="bots" src="https://github.com/user-attachments/assets/f85394bb-002b-4472-969f-e8886a53439b" />

| Setting | What it does |
|---|---|
| Treat 13-character usernames starting with 'u' as bots | Bans names like `uXXXXXXXXXXXX`. |
| Bot username prefixes | One per entry. Anyone whose name starts with one of these is banned as a bot. |
| Bot username patterns | One [regular expression](https://docs.python.org/3/library/re.html#regular-expression-syntax) per entry, case-sensitive. Use `^` and `$` to match the whole name. Invalid patterns, and patterns that match every name, are skipped and logged. |

For example, `^[a-z]+[A-Z][a-z]+[0-9]{4}$` matches names like `quietRiver4821`. Real people use names like that too (e.g. `musicLover1985`), and bots are banned permanently **even if they share enough**, so check **History** now and then and put anyone caught by mistake on the **Never ban** list.

Suspicious users and bots are handled with the same actions as leechers (ban, ignore, IP block, PM), but never get a timer.

### Slow users

<img width="1100" height="700" alt="slow-users" src="https://github.com/user-attachments/assets/d737c7c9-cc9a-4918-ad44-7aa89ab40c8a" />

| Setting | What it does |
|---|---|
| Ban / Ignore users whose average download speed from you is too low | What to do with slow users. Leave both off to only send a message. |
| Never speed ban buddies | Skip buddies. |
| Minimum download speed + Speed unit | The average speed they need to keep up, in KB/s or MB/s. |
| Length of speed check + Time unit | How long to measure each user's speed before deciding. |
| **Threshold:** Only enforce speed bans if number or size of queued downloads is above the threshold | Only check users who queued at least this many downloads **or** this much in total. |
| Number of downloads / Total size of downloads + Size unit | The threshold for the option above. |
| **Unban and message:** Unban after set amount of time + Amount of time + Time unit | Lift speed bans after a while. Only undoes bans/ignores the speed check made. |
| Send a PM to users who are too slow | Message slow users (works without ban/ignore). |
| Private message to send to users who are too slow | The message. |

## Export and import

On the **General** page:

- **Export…** saves your Never ban list, bot username prefixes, bot username patterns and custom suspicious patterns to a `.json` file. It saves the lists as shown, including changes you haven't applied yet.
- **Import…** adds the entries from such a file that you don't have yet. Nothing is removed. Check the lists, then click **Apply** to keep them (or **Undo** to drop them).

Bans, history and other settings aren't exported.

## Compatibility

Tested with Nicotine+ 3.3.11 on Linux (GTK 4). Windows, macOS and GTK 3 haven't been tested yet; please [open an issue](https://github.com/Blavkentropy1/Anti-Leecher-for-Nicotine/issues) if something doesn't work.

Nicotine+ has no official way for plugins to add a tab or a settings menu, so the plugin adds them itself. If a Nicotine+ update breaks that, the plugin logs a message and keeps working: banning, timers and chat commands carry on, and the settings fall back to Nicotine+'s normal list in **Preferences → Plugins**.

## FAQ

**Q: Isn't this gatekeeping?**

**A:** It's designed to encourage sharing in the community. Many users do share generously, and this plugin helps prioritize those connections.

**Q: But I only share 1 file because I'm shy… or have no bandwidth, storage etc...**

**A:** Understood. But this plugin prioritizes people who share. Otherwise, the people who share get punished.

**Q: Someone got banned by mistake. How do I undo it?**

**A:** Right-click them in the **Anti-Leecher** tab and choose **Unban**, or select them and click **Unban Selected**, or type `/al unban username`. They're left alone until you restart Nicotine+ or reload the plugin. After that, they can be flagged again if they still don't share enough. To stop that, choose **Add to Never Ban List** instead.

**Q: Why was this person banned?**

**A:** Look them up on **History**, or type `/al why username` in any chat. Both show the reason, how often they were caught and the files they wanted.

**Q: How do I make sure a friend never gets flagged?**

**A:** Add them as a buddy or put them on the **Never ban** list. Buddies skip the leecher checks, and the speed check too unless you turn off **Never speed ban buddies**. Never ban skips everything.

**Q: Why was someone with lots of files banned for having 0?**

**A:** The plugin asks their client for their share list, and their client sent back an empty one. That usually means their files are shared with buddies only, or they hide their shares from strangers. Unban them, or add them to **Never ban**, if you want to let them through.

**Q: What's a "suspicious pattern"?**

**A:** Some leechers share an exact, round amount of filler (like 1000 files in 50 folders) just to get past share limits. If someone's share count matches a pattern you've enabled, they're treated as a leecher even if the numbers are above your minimums.

**Q: Isn't "divisible by 25" a bit harsh?**

**A:** It can be. Real users occasionally land on round numbers, so it's off by default. Also, a banned leecher who later shares a round amount (like 2000/100) still counts as suspicious, so auto-unban won't lift their ban. Unban them by hand if that happens.

**Q: Do ban timers keep running while Nicotine+ is closed?**

**A:** Yes. The unban time is saved, so a ban that ran out in the meantime is lifted the next time you start Nicotine+.

**Q: Someone's timer ran out and they're still not sharing. What happens?**

**A:** They're checked again the next time they queue a download from you, and banned again if they still don't share enough. Turn on **Longer bans for repeat offenders** to make each ban longer.

**Q: Will the speed check unban someone I banned myself?**

**A:** No. It only lifts bans and ignores it added itself.

**Q: What does the plugin store about other people?**

**A:** For users it catches: their username, why and when they were caught and unbanned, and the names of up to 50 files they tried to download from you (as they see them, not where they are on your disk). Users who pass the check aren't stored. Everything stays in `anti_leecher.db` on your computer and is deleted after the number of days set under **Forget users…**. Turn off **Show which files detected users tried to download** if you don't want file names kept.

**Q: Can I get rid of the tab?**

**A:** Yes, see [Hiding the tab](#hiding-the-tab).

## Credits

- **BlavkEntropy1**: author.
- **C0unt_Zer0**: bot detection and minimum speed check, from AL++.

## License

[GPLv3](LICENSE). You're free to use, modify and share this plugin. If you share it, modified or not, it must stay under GPLv3 and include the source.
Based on the Leech Detector plugin that ships with Nicotine+ (© Nicotine+ Contributors, quinox).
