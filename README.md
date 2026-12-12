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
- **Bot usernames (optional).** Ban users whose name starts with a prefix you list (e.g. `optbatch`, `musicpilot`, `slsk_`), plus an optional rule for 13-character names starting with `u`. Bots stay banned even if they share enough.
- **Minimum download speed (optional).** Ban, ignore or message users who download from you too slowly. Can be limited to users with enough queued downloads, can skip buddies, and can lift the ban after a set time.
- **0-file users get a second look.** SoulseekQt only reports share counts to the server once at startup, so users who show 0 files are double-checked by asking their client directly before anything happens.
- **Auto-unban.** If a detected leecher starts sharing enough, they're unbanned and unignored automatically. Bans you made by hand are never touched.
- **Buddies are always safe.** Users on your buddy list are never flagged.
- **Never ban list.** For people you trust but don't want as buddies.
- **See who's banned and why.** The *Detected users* page shows the reason, a live countdown to the unban and simple statistics. Filter by timed or permanent bans, and unban one, several or all users.

All the optional detectors, timed bans and the speed check start **off**, so nothing new happens until you turn it on.

## Why?

Because this is **Soulseek, not Soul-take**.
If you're here just to download and not contribute, go use Spotify or rip YouTube.


## Installation

1. Copy the `Anti-Leecher-for-Nicotine` folder into your Nicotine+ plugins folder:
   - **Linux / macOS:** `~/.local/share/nicotine/plugins/`
   - **Windows:** `%AppData%\nicotine\plugins\`
2. In Nicotine+, go to **Preferences → Plugins** and enable **Anti-Leecher for Nicotine**.
3. Click **Settings** to set your minimum files/folders and choose what happens to leechers.
4. Done.

**Updating:** replace `__init__.py` and `PLUGININFO` in the plugin folder, then turn the plugin off and on again (or restart Nicotine+). Your settings are kept.

> **Don't delete the whole folder when updating.** Your ban timers, ban history and statistics are in `anti_leecher.db` (and the `-wal` / `-shm` files next to it) in the same folder. They contain other people's usernames, so don't share them.

> Don't run this alongside AL++ or another copy of Anti-Leecher. They'd act on the same users and undo each other's work.

<img width="890" height="630" alt="detected-users" src="https://github.com/user-attachments/assets/5d69df40-eaff-4dc5-9999-171824c0b34c" />

## Settings

Settings are split into pages, listed in the menu on the left. If a Nicotine+ update ever breaks the menu, the plugin falls back to one long list with the same settings.

### Leechers

<img width="890" height="630" alt="leechers" src="https://github.com/user-attachments/assets/bef3b478-214c-4058-b420-7f30ec702086" /><img width="890" height="630" alt="ban-timer" src="https://github.com/user-attachments/assets/d415f150-5105-4ba5-bc1c-eea590d46f9c" />


| Setting | What it does |
|---|---|
| Minimum shared files / folders | Users below either number are treated as leechers. |
| Ban leechers | Ban detected leechers. |
| Ignore leechers | Ignore detected leechers. |
| Block leecher IP | Also block their IP address. |
| Automatically unban/unignore… | Lift the plugin's ban/ignore when a detected leecher starts sharing enough. |

### Ban timer

<img width="890" height="630" alt="suspicious-shares" src="https://github.com/user-attachments/assets/2d604974-1951-4fe2-a3f8-a134b7337800" />
<img width="890" height="630" alt="ban-timer" src="https://github.com/user-attachments/assets/93feb881-a879-42ad-b230-1664cdf056d7" />


| Setting | What it does |
|---|---|
| Only ban/ignore leechers for a set amount of time | Turns timed bans on. Suspicious users and bots are still banned permanently. |
| Leecher ban length + Time unit | How long the first ban lasts. |
| Longer bans for repeat offenders | Use the lengths below when someone is caught again. Needs timed bans to be on. |
| 2nd, 3rd, 4th… ban | Ban lengths separated by commas, using `m`, `h`, `d`, `w` or `permanent`. The last one is used for every ban after that. |
| Forget users who haven't been banned for this many days | Once a day, deletes users from the database whose last ban ended this long ago (default 90, `0` = never). Their repeat offender count starts over. Anyone still banned is kept, and the total statistics don't change. |

With a ban length of 6 hours and the default `24h, 7d, permanent`:

| Caught | Ban |
|---|---|
| 1st time | 6 hours |
| 2nd time | 24 hours |
| 3rd time | 7 days |
| 4th time | Permanent |

The count goes back to zero when the user shares enough, when you unban them, or when you add them to the never ban list. New lengths apply from the next ban, not to timers already running.

### Never ban

| Setting | What it does |
|---|---|
| Never ban these users | These users skip every check, including the speed check. Adding someone lifts any ban the plugin gave them. |
| Add users to this list when you remove them from the detected leechers list | Also applies to **Unban Selected**, but not to **Unban All**. |

### Message

| Setting | What it does |
|---|---|
| Send PM to leechers | Send the message below when a leecher is detected. |
| Open chat tabs when sending private messages | Opens a chat tab for each message sent. |
| Private chat message | Message sent to leechers. Each line is sent separately; `%files%` and `%folders%` are replaced with your minimums. |

### Suspicious shares and bots

<img width="890" height="630" alt="suspicious-shares" src="https://github.com/user-attachments/assets/08831212-c2f8-4294-a671-0649fa9466a5" />


| Setting | What it does |
|---|---|
| Detect suspicious sharing patterns | Turns the suspicious share detector on or off. The options below it only work when this is on. |
| 1000 files / 50 folders | Built-in suspicious pattern. |
| Custom suspicious patterns | Add your own, one per entry, as `files/folders` (e.g. `1500/75`). Exact matches only. |
| File AND folder counts both divisible by 25 | Flags round counts like `150/25` or `1000/100`. |
| More folders than files | Flags users with more folders than files. |
| Keep suspicious users banned if they change their counts… | Ban circumvention: a flagged user who changes their counts soon after stays banned. |
| Ban circumvention window | How many seconds after being flagged a count change counts as circumvention (default 10). |
| Treat 13-character usernames starting with 'u' as bots | Bans names like `uXXXXXXXXXXXX`. |
| Bot username prefixes | One per entry. Anyone whose name starts with one of these is banned as a bot. |
| Bot username patterns | One [regular expression](https://docs.python.org/3/library/re.html#regular-expression-syntax) per entry, case-sensitive. Use `^` and `$` to match the whole name. Invalid patterns are skipped and logged. |

For example, `^[a-z]+[A-Z][a-z]+[0-9]{4}$` matches names like `quietRiver4821`. Real people use names like that too (e.g. `musicLover1985`), and bots are banned permanently **even if they share enough**, so check *Detected users* now and then and put anyone caught by mistake on the **Never ban** list.

Suspicious users and bots are handled with the same actions as leechers (ban, ignore, IP block, PM), but never get a timer.


### Slow users (minimum download speed)

These settings are on the **Slow users**, **Slow: threshold** and **Slow: unban + PM** pages.

| Setting | What it does |
|---|---|
| Ban / Ignore users whose average download speed from you is too low | What to do with slow users. Leave both off to only send a message. |
| Length of speed check + Time unit | How long to measure each user's speed before deciding. |
| Minimum download speed + Speed unit | The average speed they need to keep up, in KB/s or MB/s. |
| Never speed ban buddies | Skip buddies. |
| Only enforce speed bans if number or size of queued downloads is above the threshold | Only check users who queued at least this many downloads **or** this much in total. |
| Number of downloads / Total size of downloads + Size unit | The threshold for the option above. |
| Unban after set amount of time + Amount of time + Time unit | Lift speed bans after a while. Only undoes bans/ignores the speed check made. |
| Send a PM to users who are too slow | Message slow users (works without ban/ignore). |
| Private message to send to users who are too slow | The message. |

### Detected users

The top list shows everyone the plugin has caught, why, and when they'll be unbanned. Above it are the statistics: users caught today and in total, and how many started sharing afterwards.

| Control | What it does |
|---|---|
| All / Timer / Permanent | Filter the top list. |
| Unban Selected | Unban the selected users straight away. Use Ctrl or Shift to select several. |
| Unban All… | Unban everyone the filter shows, after asking first. Bans you made by hand are kept. |
| Detected leechers | The editable list. Remove names and click **Apply** to unban them. |

## FAQ

**Q: Isn't this gatekeeping?**

**A:** It's designed to encourage sharing in the community. Many users do share generously, and this plugin helps prioritize those connections.

**Q: But I only share 1 file because I'm shy… or have no bandwidth, storage etc...**

**A:** Understood. But this plugin prioritizes people who share. Otherwise, the people who share get punished.

**Q: Someone got banned by mistake. How do I undo it?**

**A:** Open the plugin settings, go to **Detected users**, select them and click **Unban Selected**. They're left alone until you restart Nicotine+ or reload the plugin. After that, they can be flagged again if they still don't share enough. To stop that, add them to **Never ban**.

**Q: How do I make sure a friend never gets flagged?**

**A:** Add them as a buddy or put them on the **Never ban** list. Buddies skip the leecher checks, and the speed check too unless you turn off **Never speed ban buddies**. Never ban skips everything.

**Q: Why was someone with lots of files banned for having 0?**

**A:** The plugin asks their client for their share list, and their client sent back an empty one. That usually means their files are shared with buddies only, or they hide their shares from strangers. Remove them from **Detected leechers** (or add them to **Never ban**) if you want to let them through.

**Q: What's a "suspicious pattern"?**

**A:** Some leechers share an exact, round amount of filler (like 1000 files in 50 folders) just to get past share limits. If someone's share count matches a pattern you've enabled, they're treated as a leecher even if the numbers are above your minimums.

**Q: Isn't "divisible by 25" a bit harsh?**

**A:** It can be. Real users occasionally land on round numbers, so it's off by default. Also, a banned leecher who later shares a round amount (like 2000/100) still counts as suspicious, so auto-unban won't lift their ban. Remove them from **Detected leechers** by hand if that happens.

**Q: Do ban timers keep running while Nicotine+ is closed?**

**A:** Yes. The unban time is saved, so a ban that ran out in the meantime is lifted the next time you start Nicotine+.

**Q: Someone's timer ran out and they're still not sharing. What happens?**

**A:** They're checked again the next time they queue a download from you, and banned again if they still don't share enough. Turn on **Longer bans for repeat offenders** to make each ban longer.

**Q: Will the speed check unban someone I banned myself?**

**A:** No. It only lifts bans and ignores it added itself.


## Credits

- **BlavkEntropy1**: author.
- **C0unt_Zer0**: bot detection and minimum speed check, from AL++.

## License

[GPLv3](LICENSE). You're free to use, modify and share this plugin. If you share it, modified or not, it must stay under GPLv3 and include the source.
Based on the Leech Detector plugin that ships with Nicotine+ (© Nicotine+ Contributors, quinox).
