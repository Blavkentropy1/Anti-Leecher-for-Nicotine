## What is this?

A **personal plugin** for [Nicotine+](https://github.com/Nicotine-Plus/nicotine-plus).
When someone queues a download from you, it checks how much they share. If it's not enough, it acts.

**What it catches**

- **Leechers.** Users who share fewer files or folders than your minimums are banned, ignored and IP blocked.
- **Fake shares.** Exact "filler" amounts used to get past share limits, like `1000 files / 50 folders`, plus your own patterns. Suspicious users are double-checked against their real share list before they're banned.
- **Spoofed share counts.** Users whose real share list has far fewer files than they claim to the server.
- **Private-only sharers.** Users whose shares are mostly locked (buddies-only) folders. Only public files count.
- **Blocked folder structures (optional).** Users whose public files are nearly all in folders you list, by name or regular expression, e.g. only their downloads folder (`Downloads`, `Soulseek Downloads\complete`, …).
- **Bots.** Usernames that start with known bot prefixes (like `slsk-`) or match your own patterns.
- **Slow users (optional).** Users who download from you too slowly.

**What it does about it**

- **Timed bans that get longer.** By default, 1 hour the first time, then 7 days, 30 days and 90 days. You choose the lengths, or add `permanent` at the end.
- **Second chances.** When a ban ends, the user is checked again on their next download. If they now share enough, they're let in and their count starts over.
- **Its own tab in Nicotine+** with everyone who's banned, a searchable History, Statistics, and every setting, so you never need to open Preferences.
- **Ban anyone by hand,** as a chosen ban (1st, 2nd… or permanent), from a button, the right-click menu or a chat command.
- **Buddies and your Never ban list are always safe.**

It comes set up with a **recommended setup** that works for most people. The basics are on one page; the rest is hidden behind an **Advanced** switch.

> [!WARNING]
> **Nicotine+ 3.4 (development builds, e.g. 3.4.0.dev2):** support is new and may not be stable yet. 3.4 changed parts of Nicotine+ the plugin relies on, and later 3.4 builds may change more. The settings window, Statistics, dialogs, the right-click menu and share list checks have been fixed and tested, but not yet over a long time with real traffic. If Nicotine+ shows an error or quits, please [open an issue](https://github.com/Blavkentropy1/Anti-Leecher-for-Nicotine/issues) with the error text. Nicotine+ 3.3 is the tested and recommended version.

## Why?

Because this is **Soulseek, not Soul-take**.
If you're here just to download and not contribute, go use Spotify or rip YouTube.

## Installation

1. Copy the `Anti-Leecher-for-Nicotine` folder into your Nicotine+ plugins folder:
   - **Linux / macOS:** `~/.local/share/nicotine/plugins/`
   - **Windows:** `%AppData%\nicotine\plugins\`
2. In Nicotine+, go to **Preferences → Plugins** and enable **Anti-Leecher for Nicotine**.
3. Open the new **Anti-Leecher** tab (last in the row of tabs) and check the **Basics** page. The recommended setup is already on, so you only need to change what you want to, then click **Apply**.

Keep the folder name free of spaces. Nicotine+ can't save the plugin's settings otherwise, and the plugin warns you in the log if that happens.

**Updating:** replace the plugin folder with the new one, then restart Nicotine+ (or turn the plugin off and on in **Preferences → Plugins**). Your settings, bans, history and statistics are kept, since they aren't stored in the plugin folder (see [Where your data is kept](#where-your-data-is-kept)).

> Don't run this alongside AL++ or another copy of Anti-Leecher. They'd act on the same users and undo each other's work.

## The recommended setup

This is what a new install starts with, and what **Reset to Defaults…** puts back:

| | |
|---|---|
| Minimums | 1000 files in 50 folders |
| Leechers | Banned, ignored and IP blocked |
| First ban | 1 hour |
| Repeat bans | 7 days, then 30 days, then 90 days every time after that |
| Fake shares | Exactly 1000 files / 50 folders, and more folders than files, are banned after a double check |
| Share list check | Every new user's share list is checked while they download (spoofing and private-only shares are banned) |
| Bots | Names starting with `slsk-`, and 13-character names starting with `u`, are banned |
| Message to leechers | Off |
| Slow users | Off |

## The Anti-Leecher tab

The plugin adds an **Anti-Leecher** tab to the main window. Drag it to wherever you like among the other tabs; it stays there after a restart. The menu on the left switches between the lists and the settings.

### Detected users

Everyone the plugin has banned right now, with the reason, how many times they've been caught, how much they share, the files they wanted, and when they'll be unbanned. The countdowns update live.

| Control | What it does |
|---|---|
| Counter at the top | How many users are banned right now, and how many have been caught in total. Below it: caught today, how many started sharing afterwards, and slow users. |
| Search | Filter by name, reason or file name. |
| All / Timer / Permanent | Show everyone, only bans with a timer, or only permanent bans. |
| Ban | Only show users on their 1st, 2nd, 3rd, or 4th-or-later ban. |
| Reason | Only show users banned for one reason: Leecher, Mostly private, Spoofed, Suspicious shares, Folder structure, No share list (it didn't arrive in time), Bot, By hand, or Slow user. |
| Sort by | Unban soonest, Most time left, Newest ban, Oldest ban, Most bans, or Name. |
| Unban Selected | Unban the selected users straight away. |
| Unban All… | Unban everyone the filter shows, after asking first. While you're searching it only unbans the users that match. |
| Ban a User… | Ban someone by name (see [Banning by hand](#banning-by-hand)). |

The filter and sort choices are remembered after a restart.

Selecting works like other apps: **click** selects one user, **Shift-click** selects a range, **Ctrl-click** adds or removes one, and **Ctrl+A** selects everyone. **Hover** over a user to see every file they tried to download (up to the 50 most recent).

Colours: a red status and name is banned, amber is banned for a while, green is unbanned or sharing now, grey is paused or ended. The line under a name, why they were caught, uses the Statistics page's colours. The sidebar shows how many each list holds.

Keyboard: **Ctrl+F** searches, **Ctrl+B** opens **Ban a User…**, **Delete** unbans the selected users (it asks first; on IP Blocks it unblocks them).

The **⋯ More** menu holds **Unban All…**, **Export Bans…**, **Export Permanent Bans…**, **Import Bans…**, **Export Settings…**, **Import Settings…**, **Reset Statistics…** and **Reset Settings to Defaults…**.

### Traders

People who trade files but don't share them. Type a name and a note (e.g. *offered trades in chat*) and click **➕ Add Trader**. Everyone here is banned with the reason *Trader: trades files, doesn't share*, with no end date, for as long as they're on the list (banned, ignored and IP blocked as your Basics settings say). Change a note right in its row; **Remove** unbans them. The Never ban list always wins. **Export Traders…** saves only the traders, with their notes.

### History

Everyone in the plugin's database, most recent first: whether they're a leecher or a slow user, how often they were caught and why, whether they're still banned, and when and why they were unbanned (timer ran out, unbanned by hand, started sharing, never ban list) or their ban was changed. **Hover** over a user for their full timeline and file list.

Filter by **All / Timer / Permanent / Unbanned / Now sharing / Folder structure** and by ban number. **Folder structure** shows users banned by the folder structure check (Share checks page). The **Reason** dropdown shows users caught for one reason: Leecher, Mostly private, Spoofed, Suspicious shares, Folder structure, No share list (it didn't arrive in time), Bot, By hand, or Slow user. **Now sharing** shows users who aren't banned and were found sharing enough since their last ban (they started sharing, or their latest check passed); their row says *Sharing now (checked …)*. Users nobody has checked since their ban ended aren't included, as it isn't known yet. You can also sort by Latest activity, Unban soonest, Most time left, Newest ban, Oldest ban, Recently unbanned, Most bans, or Name. The search finds names, reasons, unban reasons and file names. There's a **Ban a User…** button here too.

Users disappear from History once they're forgotten (see **Forgetting users** under [Ban timer](#ban-timer)).

### Statistics

What happened to everyone who requested files from you, for **Today**, the last **7 days**, the last **30 days** or **All time**:

- **One bar split by result:** Sharers, Leechers, Mostly private, Spoofed, Suspicious shares and Bots. Hover over a part for the exact number.
- **The figures beside it:** how many users had each result, and what share of the total that is.
- **Share counts of everyone but sharers,** grouped by result (Leechers, Mostly private, Spoofed, Suspicious shares, Bots), the 10 most common in each, e.g. `1000 files / 50 folders: 10 users`. Useful for spotting new fake-share patterns to add, and seeing what leechers share.
  - **Show** picks which share counts are listed: only those seen at least a number of times, i.e. that at least that many users had (*Seen 2+ times*, the default, up to *Seen 10+ times*), or *All*. Share counts many users have in common are often fake-share patterns. A filtered list shows up to 25 in each result, with "…and N more".

Each user counts once, with the result of their latest check. Buddies and users you ban by hand aren't counted. **Reset Statistics…** clears the figures without touching bans or History. Statistics can be turned off on the **Other** page.

### Right-click menu

Right-click anyone on **Detected users** or **History** for Nicotine+'s usual user menu (view profile, send message, browse files, add buddy, ban/ignore, show IP), plus:

| Item | What it does |
|---|---|
| Recheck | Download their share list again and check it now. If they pass, they're unbanned. If they fail, they're banned. |
| Ban as Leecher… | Ban them by hand, choosing which ban it is (see below). Also changes the ban of someone already banned. |
| Add or Edit Note… | A note of your own, e.g. `Bot That Downloads Artwork`, shown on the right under their status in Detected users and History. Search finds it, and it stays if they're caught again. Leave it empty to remove it. Their ban doesn't change. |
| Ban Permanently | Ban them forever. Sharing enough doesn't lift it. |
| Unban | Lift the plugin's ban. |
| Add to Never Ban List | Lift the ban and never check this user again. |

If you right-click a user who's part of a selection, these act on everyone selected.

### Banning by hand

**Ban a User…** (on Detected users and History) and **Ban as Leecher…** (right-click) open a box asking who to ban and which ban it should be:

- **1st ban (1 hour), 2nd ban (7 days), 3rd ban (30 days), 4th ban (90 days)**, following your Ban timer settings, or **Permanent**.
- **Their next ban is picked for you** as you type a name: someone new gets the 1st ban, someone with two bans behind them gets the 3rd, and after the last one it picks Permanent. You can pick a different one.
- **Already banned?** Choosing a ban changes theirs, starting from now. They don't get your leecher message twice, and History shows "Ban changed".
- **Several names,** separated by commas, all get the same ban.
- **Note (optional):** say why, e.g. `alt account of someone`. It's shown on the right under their status, and the search finds it. Changing a ban with a new note replaces the old one.

They're treated like a caught leecher: banned, ignored and IP blocked as your settings say, and unbanned early if they start sharing enough (except Permanent). Banning someone by hand takes them off the Never ban list.

### Changing settings

The other pages in the menu hold the settings (see [Settings](#settings) below). Change what you like, then click **Apply** at the bottom; **Undo** puts back the last saved settings. "Not applied yet" shows when you have changes that aren't saved. They're kept if you switch to another tab and come back.

- **Advanced switch** (bottom left): the menu shows the basic pages (**Basics, Lists, Ban timer**) by default. Turn on **Advanced** to also see **Share checks, Suspicious shares, Bots, Slow users** and **Other**.
- **Greyed-out options** don't apply with your current choices, e.g. the ban length while the ban timer is off. The grey note under some options explains why.
- **Check these settings:** if a setting doesn't do what you'd expect, such as a GB setting that lets people under your minimums through, or a repeat ban length it can't read, a warning appears at the top of every page. It updates as you change things, and disappears once it's fixed.
- **Reset to Defaults…** at the bottom of **Basics** puts every option back to the [recommended setup](#the-recommended-setup). Your Never ban and Permanent bans lists, everyone currently banned and History are kept. Nothing is saved until you click **Apply**.

### Hiding the tab

Turn off **Show the Anti-Leecher tab in the main window** on the **Other** page (Advanced) and click **Apply**. The settings are still in **Preferences → Plugins → Anti-Leecher for Nicotine → Settings**, which has the same pages. Turn the option back on there to get the tab back.

## Chat commands

Type these in any chat room or private chat. In a private chat you can leave out the username to mean the person you're talking to.

| Command | What it does |
|---|---|
| `/al status` | How many users are banned now (with a timer and permanent), and the statistics. |
| `/al why username` | Why they were caught, how often, whether they're still banned, how much they share, and the files they wanted. |
| `/al recheck username` | Download their share list again and check it now. |
| `/al leech username` | Ban them as a leecher, as their next ban. |
| `/al ban username` | Ban them permanently. |
| `/al unban username` | Lift the plugin's ban. |
| `/al never username` | Add them to the Never ban list, which also lifts their ban. |

`/antileecher` works too, and the commands are listed in `/help`. The replies are only shown to you.

## Settings

If a Nicotine+ update ever breaks the menu, the settings fall back to one long list in **Preferences → Plugins** with the same options.

### Basics

| Setting | What it does |
|---|---|
| Minimum shared files / folders | Users below either number are leechers. |
| Ban leechers | They can't download from you. |
| Ignore leechers | Hides their chat messages and stops answering their searches. |
| Block leechers' IP address | Also stops other accounts on the same connection. If the IP isn't known yet, it's looked up from the server. |
| Unban leechers early if they start sharing enough | Lifts the ban, ignore and IP block the plugin made. This doesn't happen on a schedule: it happens when Nicotine+ gets new share counts for them, e.g. when you browse them, use Recheck, or their ban ends and they try again. Permanent bans are never lifted this way. |
| Check every new user's share list while they download | Everyone who meets your minimums is let in straight away, and their share list is checked in the background. Only public files count, so users sharing mostly locked folders are banned, and so are users whose share list has far fewer files than they claim. Can't be used together with **Users who meet the minimums** (Share checks). |
| Check users who passed again after this many hours | Default 24. The next time they download after that, they're checked again, which catches people who pass and then remove their shares while Nicotine+ keeps running. `0` = only once until Nicotine+ restarts. |
| Ban suspicious sharing patterns | Turns on the suspicious share checks, including those on the Suspicious shares page. |
| Ban users sharing exactly 1000 files in 50 folders | The most common fake share. |
| Send leechers a private message telling them why | Off by default. |
| Message to send to leechers | `%files%` and `%folders%` are replaced with your minimums. Each line is sent separately, and too many lines may get you temporarily banned for spam. |

### Lists

| Setting | What it does |
|---|---|
| Never ban | These users aren't checked at all, including the speed check. Adding someone lifts any ban the plugin gave them. |
| Permanent bans | These users are banned forever, and sharing enough doesn't unban them. Removing a name here, unbanning them, or adding them to Never ban lets them back. |
| Free folders | Anyone can download from these shared folders without being checked. Write the folder's name as other users see it (e.g. `Books`) or its full path on your computer (e.g. `/data/books`); subfolders count too. To keep a folder inside a free one checked, add it with `!` in front, e.g. `PDF` and `!PDF/Private`. **Choose from Your Shares…** under the list opens your shared folders as a tree with tick boxes, so you don't have to type any of this: tick a folder to free everything in it, open it and untick a folder inside to keep that one checked. A dash means some folders inside are set differently. Someone who only takes PDFs from `Books` is never checked, but asking for anything from another folder, such as `Music`, checks them as usual. The speed check still applies. |

### Ban timer

| Setting | What it does |
|---|---|
| Unban leechers after a while | Off means leechers are banned forever. Bots and suspicious shares are always banned forever. |
| Ban them for + Minutes or hours | How long the first ban lasts. `0` means forever. |
| Ban repeat leechers for longer | Use the lengths below when someone is caught again. |
| Their next bans, in order | Lengths separated by commas, using `m`, `h`, `d`, `w` or `permanent`. The last one is used every time after that. |
| Forget users this many days after their last ban ended | Once a day, deletes users whose last ban ended this long ago (default 90, `0` = never): their History, the files they wanted and their share size. If they leech again it counts as their 1st ban. Anyone banned right now is never forgotten. Statistics also only keep this many days. |

With the default `1 hour` and `7d, 30d, 90d`:

| Caught | Ban |
|---|---|
| 1st time | 1 hour |
| 2nd time | 7 days |
| 3rd time | 30 days |
| 4th time and after | 90 days |

The count starts over when the user shares enough, when you unban them, when you add them to the Never ban list, or when they're forgotten. New lengths apply from the next ban, not to timers already running.

### Share checks (Advanced)

| Setting | What it does |
|---|---|
| Count users as spoofing if their share list has less than this % of what they claim | Default 50. With 50, someone who claims 2000 files but whose share list has only 900 is banned. `0` = off. |
| When someone has too few files or folders, download their share list before banning them | Records how much they share (shown in Detected users and `/al why`). |
| Let them download anyway if they share at least this many GB | `0` (default) means your minimums always win. Above `0`, people under your minimums who share big files are let through. |
| Wait this many seconds for a share list | Users under your minimums or with suspicious shares are banned anyway if it doesn't arrive in time. |
| Also ban users who meet the minimums if their share list doesn't arrive in time | Off by default. Fake clients often never send their share list, and since they can already download from you, a missing one is a warning sign. Honest users can miss it now and then (e.g. if they go offline), so they get your normal timed ban. Only works when every new user is checked or **Users who meet the minimums** is set. |
| Ban users whose public files are mostly in these folders | **Folder structure.** Off by default. Counted as leechers, with the usual timed bans. Only checked when their share list is downloaded, so keep **Check every new user's share list** (Basics) on. |
| Ban them if at least this % of their public files are in these folders | Default 90. |
| Folder names, or re: and a regular expression | A plain name matches a whole folder name anywhere in the path, e.g. `complete` matches `Soulseek Downloads\complete\Artist\Album`, but not `Complete Albums`. An entry starting with `re:` is a [regular expression](https://docs.python.org/3/library/re.html#regular-expression-syntax) searched in the whole path, with `/` between folders: `re:^soulseek downloads/(in)?complete/` or `re:download` (any folder with "download" in its name). Neither is case-sensitive. Invalid patterns, and patterns that match every folder (like `re:.*`), are skipped. Default: Downloads, Download, Soulseek Downloads, Nicotine Downloads, complete, completed, incomplete, Received Files. Some honest users keep their whole library in a folder like these, so check **History** now and then. |
| **Users who meet the minimums:** also check users with fewer than this many files / folders | Their share list is downloaded, and they're banned if they share less than the GB above. Does nothing while the GB is `0`, and can't be used while every new user is checked. |

### Suspicious shares (Advanced)

| Setting | What it does |
|---|---|
| Double check suspicious users before banning them | Their share list is downloaded to check their real numbers first. |
| Ban users whose file and folder counts are both multiples of 25 | e.g. `150/25` or `1000/100`. Off by default, since real users sometimes land on round numbers. |
| Ban users with more folders than files | |
| Keep suspicious users banned if they change their counts right after being caught | Fake clients often add a file or two to get past the check. |
| Counts as "right after" within this many seconds | Default 10. |
| Also ban these exact counts | Your own patterns, as `files/folders` (e.g. `1500/75`). Exact matches only. |

### Bots (Advanced)

| Setting | What it does |
|---|---|
| Ban 13-character usernames starting with 'u' as bots | Bans names like `uXXXXXXXXXXXX`. |
| Ban usernames starting with any of these as bots | One per entry, e.g. `slsk-`, `optbatch`, `musicpilot`. |
| Ban usernames matching these patterns as bots | One [regular expression](https://docs.python.org/3/library/re.html#regular-expression-syntax) per entry, case-sensitive. Use `^` and `$` to match the whole name. Invalid patterns, and patterns that match every name, are skipped and logged. |

For example, `^[a-z]+[A-Z][a-z]+[0-9]{4}$` matches names like `quietRiver4821`. Real people use names like that too (e.g. `musicLover1985`), and bots are banned forever **even if they share enough**, so check **History** now and then and put anyone caught by mistake on the **Never ban** list.

### Slow users (Advanced)

| Setting | What it does |
|---|---|
| Ban / Ignore users who download from you too slowly | Leave both off to only send a message. |
| Never ban buddies for being slow | |
| Slowest speed allowed + KB/s or MB/s | The average speed they need to keep up. |
| Measure their average speed over + Seconds, minutes or hours | How long to measure before deciding. |
| Only check the speed of users who have a lot queued | Only users with at least this many downloads queued, **or** this much queued in total. |
| Unban slow users after a while + Unban them after | Lifts only the bans the speed check made. |
| Send slow users a private message + the message | Works even with ban and ignore off. |

### Other (Advanced)

| Setting | What it does |
|---|---|
| Quiet log | Only log bans, unbans and problems. Leaves out the lines about users who pass the checks and checks still under way, so the bans are easy to find. Off by default. |
| Keep statistics | For the Statistics page. |
| Remember which files caught users tried to download | Shown in Detected users and History. Only caught users' files are kept. |
| Show the Anti-Leecher tab in the main window | See [Hiding the tab](#hiding-the-tab). |
| When you unban someone, also add them to the Never ban list | Applies to Unban Selected, Unban in the right-click menu and `/al unban`, but not Unban All. |
| Open a chat tab when a message is sent to a leecher or slow user | |
| Export… / Import… | See below. |

## Export and import

On the **Other** page (Advanced):

- **Export…** saves every setting and list to a `.json` file, including changes you haven't applied yet. Tick **Also back up the ban database** to save a copy of the database (bans, timers, History, files wanted, share sizes) next to it.
- **Import…** shows the file's settings in the pages and adds the list entries you don't have yet. Nothing is removed from your lists. Check the pages, then click **Apply** to keep them (or **Undo** to drop them). Files exported by older versions, which only held the lists, can be imported too.

### Bans (CSV)

In the **⋯ More** menu on Detected users:

- **Export Bans…** saves everyone banned now to a `.csv` file, for a spreadsheet, a backup or to share with a friend: `user, kind, reason, ban number, ends, permanent, note`. **Export Permanent Bans…** saves only bans with no end date (not traders); **Export Traders…** on the Traders page only the traders.
- **Import Bans…** bans everyone in such a file who isn't banned yet, with the same reason, ban number and end time; bans that have ended are skipped, and so is anyone on your Never ban list. A file you make yourself only needs a `user` column. A reason starting with *Trader* puts them on the Traders list.
- **Community ban list:** [`community/ban-list.csv`](community/ban-list.csv) is a list maintained by the plugin's users; import it with **Import Bans…**. To suggest someone, [open an issue](https://github.com/Blavkentropy1/Anti-Leecher-for-Nicotine/issues/new/choose) with the **Ban list submission** form: the username, the reason and what you saw. A maintainer checks each one before it's added. Lines starting with `#` in a bans file are notes and are skipped.
- **Importing bans** (Lists page): **Add to my bans** keeps everyone you've banned; **Replace** unbans everyone who isn't in the file.

To restore a database backup: turn the plugin off, replace `anti_leecher.db` in your Nicotine+ data folder with the backup, and turn the plugin on again.

## Where your data is kept

Your bans, timers, History and Statistics are in `anti_leecher.db` in the Nicotine+ data folder, **not** the plugin folder, so updating the plugin can't delete them:

- **Linux / macOS:** `~/.local/share/nicotine/anti_leecher.db`
- **Windows:** `%AppData%\nicotine\anti_leecher.db`

Older versions kept it in the plugin folder. The plugin moves it automatically the first time it starts.

Your settings are saved by Nicotine+ in its own config file, like any other plugin's.

> **Keep `anti_leecher.db` private.** It contains other people's usernames, and the names of the files they tried to download from you, which shows your own folder names.

## Compatibility

| Nicotine+ | Status |
|---|---|
| **3.3** | Tested with 3.3.11 on Linux (GTK 4). Recommended. |
| **3.4 development builds** | Works with 3.4.0.dev2 (tested on the Windows portable build, GTK 4), but **may not be stable**: 3.4 isn't finished, and each new build can change things the plugin relies on. |

macOS and GTK 3 haven't been tested yet. Please [open an issue](https://github.com/Blavkentropy1/Anti-Leecher-for-Nicotine/issues), with the error text if there is one, if something doesn't work.

Nicotine+ has no official way for plugins to add a tab or a settings menu, so the plugin adds them itself. If a Nicotine+ update breaks that, the plugin logs a message and keeps working: banning, timers and chat commands carry on, and the settings fall back to Nicotine+'s normal list in **Preferences → Plugins**.

## FAQ

**Q: Isn't this gatekeeping?**

**A:** It's designed to encourage sharing in the community. Many users do share generously, and this plugin helps prioritize those connections.

**Q: But I only share 1 file because I'm shy… or have no bandwidth, storage etc...**

**A:** Understood. But this plugin prioritizes people who share. Otherwise, the people who share get punished.

**Q: Someone got banned by mistake. How do I undo it?**

**A:** Right-click them in the **Anti-Leecher** tab and choose **Unban**, or select them and click **Unban Selected**, or type `/al unban username`. They can be caught again later if they still don't share enough. To stop that, choose **Add to Never Ban List** instead.

**Q: Why was this person banned?**

**A:** Look them up on **History**, or type `/al why username` in any chat. Both show the reason, how often they were caught and the files they wanted.

**Q: Someone shares lots of big files but has fewer files than my minimums. Can I let them in?**

**A:** Yes: on **Share checks** (Advanced), turn on downloading the share list before banning, and set **Let them download anyway if they share at least this many GB** above `0`. Leave it at `0` if your file and folder minimums should always win. A warning at the top of every page reminds you when this is letting people through.

**Q: How do I make sure a friend never gets flagged?**

**A:** Add them as a buddy or put them on the **Never ban** list. Buddies skip the leecher checks, and the speed check too unless you turn off **Never ban buddies for being slow**. Never ban skips everything.

**Q: Why was someone with lots of files banned?**

**A:** Their share list didn't back up their numbers. Either their files are mostly in locked (buddies-only) folders, which don't count, or their share list had far fewer files than they claimed to the server (spoofing). `/al why username` shows which. Unban them, or add them to **Never ban**, if you want to let them through.

**Q: What's a "suspicious pattern"?**

**A:** Some leechers share an exact, round amount of filler (like 1000 files in 50 folders) just to get past share limits. If someone's share count matches a pattern you've enabled, they're double-checked and then banned, even if the numbers are above your minimums.

**Q: Does it recheck banned users on a schedule?**

**A:** No. While someone is banned, Nicotine+ turns their downloads away before the plugin sees them. They're checked again when their ban ends and they try to download, or straight away if you use **Recheck**.

**Q: Do ban timers keep running while Nicotine+ is closed?**

**A:** Yes. The unban time is saved, so a ban that ran out in the meantime is lifted the next time you start Nicotine+.

**Q: Will the speed check unban someone I banned myself?**

**A:** No. It only lifts bans and ignores it added itself.

**Q: What does the plugin store about other people?**

**A:** For users it catches: their username, why and when they were caught and unbanned, how much they share, and the names of up to 50 files they tried to download from you (as they see them, not where they are on your disk). For the Statistics page: the username, result and share counts of everyone it checked. Everything stays in `anti_leecher.db` on your computer and is deleted after the number of days set under **Forgetting users**. Turn off **Keep statistics** or **Remember which files caught users tried to download** on the **Other** page if you don't want those kept.

**Q: Can I get rid of the tab?**

**A:** Yes, see [Hiding the tab](#hiding-the-tab).

## Credits

- **BlavkEntropy1**: author.
- **C0unt_Zer0**: bot detection and minimum speed check, from AL++.

## License

[GPLv3](LICENSE). You're free to use, modify and share this plugin. If you share it, modified or not, it must stay under GPLv3 and include the source.
Based on the Leech Detector plugin that ships with Nicotine+ (© Nicotine+ Contributors, quinox).
