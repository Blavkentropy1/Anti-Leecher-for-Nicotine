## What is this?

A **personal plugin** for [Nicotine+](https://github.com/Nicotine-Plus/nicotine-plus).
When someone queues a download from you, it checks how much they share. If it's not enough, it acts:

- **Leechers get banned and ignored.** You set the minimum number of shared files and folders.
- **IP blocking (optional).** Blocks the leecher's IP too. If the IP isn't known yet, it's looked up from the server automatically.
- **Warning message (optional).** Send leechers a private message telling them to start sharing, or don't.
- **Suspicious share detector.** Catches users sharing exact "fake" amounts often used to get past share limits. `1000 files / 50 folders` is built in, and you can add your own patterns.
- **0-file users get a second look.** SoulseekQt only reports share counts to the server once at startup, so users who show 0 files are double-checked by asking their client directly before anything happens.
- **Auto-unban.** If a detected leecher starts sharing enough, they're unbanned and unignored automatically. Bans you made by hand are never touched.
- **Buddies are always safe.** Users on your buddy list are never flagged.
- **Undo from the settings.** Remove someone from the *Detected leechers* list and their ban, ignore and IP block are lifted in Nicotine+.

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

<img width="1199" height="2064" alt="Screenshot_20261206_151304" src="https://github.com/user-attachments/assets/04b17f35-8e88-47fe-a292-c300fc67364e" />

## Settings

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
| Detect suspicious sharing patterns | Turns the suspicious share detector on or off. |
| 1000 files / 50 folders | Built-in suspicious pattern. |
| Custom suspicious patterns | Add your own, one per entry, as `files/folders` (e.g. `1500/75`). Exact matches only. |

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

**A:** Some leechers share an exact, round amount of filler (like 1000 files in 50 folders) just to get past share limits. If someone's share count exactly matches a pattern you've enabled, they're treated as a leecher even if the numbers are above your minimums.


## License

[GPLv3](LICENSE). You're free to use, modify and share this plugin. If you share it, modified or not, it must stay under GPLv3 and include the source.
Based on the Leech Detector plugin that ships with Nicotine+ (© Nicotine+ Contributors, quinox).
