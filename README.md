## What is this?

A **personal plugin** for [Nicotine+](https://github.com/Nicotine-Plus/nicotine-plus).
When someone queues a download from you, it checks how much they share. If it's not enough, it acts:

- **Leechers get banned and ignored.** You set the minimum number of shared files and folders.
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
- **Undo from the settings.** Remove someone from the *Detected leechers* list and their ban, ignore and IP block are lifted in Nicotine+.

All the optional detectors and the speed check start **off**, so nothing new happens until you turn it on.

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

**Updating:** replace the folder, then turn the plugin off and on again (or restart Nicotine+). Your settings are kept.

> Don't run this alongside AL++ or another copy of Anti-Leecher. They'd act on the same users and undo each other's work.

<img width="1199" height="2064" alt="Screenshot_20261206_151304" src="https://github.com/user-attachments/assets/04b17f35-8e88-47fe-a292-c300fc67364e" />

## Settings

### Leechers

| Setting | What it does |
|---|---|
| Private chat message | Message sent to leechers. Each line is sent separately; `%files%` and `%folders%` are replaced with your minimums. |
| Open chat tabs when sending private messages | Opens a chat tab for each message sent. |
| Minimum shared files / folders | Users below either number are treated as leechers. |
| Send PM to leechers | Send the message above when a leecher is detected. |
| Ban leechers | Ban detected leechers. |
| Ignore leechers | Ignore detected leechers. |
| Block leecher IP | Also block their IP address. |
| Automatically unban/unignore… | Lift the plugin's ban/ignore when a detected leecher starts sharing enough. |
| Detected leechers | Everyone the plugin has flagged. Remove a name to unban them. |

### Suspicious shares and bots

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

Suspicious users and bots are handled with the same actions as leechers (ban, ignore, IP block, PM).

### Minimum download speed

| Setting | What it does |
|---|---|
| Ban / Ignore users whose average download speed from you is too low | What to do with slow users. Leave both off to only send a message. |
| Length of speed check + Time unit | How long to measure each user's speed before deciding. |
| Minimum download speed + Speed unit | The average speed they need to keep up, in KB/s or MB/s. |
| Never speed ban buddies | Skip buddies. |
| Only enforce speed bans if number or size of queued downloads is above the threshold | Only check users who queued at least this many downloads **or** this much in total. |
| Number of downloads / Total size of downloads + Size unit | The threshold for the option above. |
| Unban after set amount of time + Amount of time + Time unit | Lift speed bans after a while. Only undoes bans/ignores the speed check made. Nicotine+ must stay open. |
| Send a PM to users who are too slow | Message slow users (works without ban/ignore). |
| Private message to send to users who are too slow | The message. |

## FAQ

**Q: Isn't this gatekeeping?**

**A:** It's designed to encourage sharing in the community. Many users do share generously, and this plugin helps prioritize those connections.

**Q: But I only share 1 file because I'm shy… or have no bandwidth, storage etc...**

**A:** Understood. But this plugin prioritizes people who share. Otherwise, the people who share get punished.

**Q: Someone got banned by mistake. How do I undo it?**

**A:** Open the plugin settings, remove them from **Detected leechers** and click OK. Their ban, ignore and IP block are lifted within a couple of seconds. They're safe until you restart Nicotine+. After that, they can be flagged again if they still don't share enough.

**Q: How do I make sure a friend never gets flagged?**

**A:** Add them as a buddy. Buddies are always skipped.

**Q: Why was someone with lots of files banned for having 0?**

**A:** The plugin asks their client for their share list, and their client sent back an empty one. That usually means their files are shared with buddies only, or they hide their shares from strangers. Remove them from **Detected leechers** (or add them as a buddy) if you want to let them through.

**Q: What's a "suspicious pattern"?**

**A:** Some leechers share an exact, round amount of filler (like 1000 files in 50 folders) just to get past share limits. If someone's share count matches a pattern you've enabled, they're treated as a leecher even if the numbers are above your minimums.

**Q: Isn't "divisible by 25" a bit harsh?**

**A:** It can be. Real users occasionally land on round numbers, so it's off by default. Also, a banned leecher who later shares a round amount (like 2000/100) still counts as suspicious, so auto-unban won't lift their ban. Remove them from **Detected leechers** by hand if that happens.

**Q: A speed ban didn't lift after I restarted Nicotine+.**

**A:** Timed speed unbans only run while Nicotine+ is open. If you close it before the time is up, unban the user by hand.

**Q: Will the speed check unban someone I banned myself?**

**A:** No. It only lifts bans and ignores it added itself.


## Credits

- **BlavkEntropy1**: author.
- **C0unt_Zer0**: bot detection and minimum speed check, from AL++.

## License

[GPLv3](LICENSE). You're free to use, modify and share this plugin. If you share it, modified or not, it must stay under GPLv3 and include the source.
Based on the Leech Detector plugin that ships with Nicotine+ (© Nicotine+ Contributors, quinox).
