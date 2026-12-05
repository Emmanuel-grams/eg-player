<p align="center">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="assets/egplayer-light.png">
    <img src="assets/egplayer.png" width="160" alt="Lyrelight icon">
  </picture>
</p>

# Lyrelight

A fast, lightweight Windows video player with frame-accurate scrubbing, playback speed in any
percentage, pixel-level detail viewing and a small DaVinci Resolve-style editor. And a music player, with bit-perfect sound
and three looks.
Until version 1.4 it was called EG Player.

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/preview.png">
    <img src="docs/preview.webp" width="900" alt="A short film of Lyrelight: the media browser, the player frame by frame, movie mode, enhancements, the equalizer, the editor, high contrast, and the screen saver">
  </picture>
  <br>
  <sub>The player itself, one minute. <a href="https://github.com/Emmanuel-grams/lyrelight/raw/main/docs/preview.mp4">Download the sharper film (MP4, 7 MB)</a>. The videos in it were painted for it.</sub>
</p>

- **Plays almost any video:** MP4, MKV, MOV, AVI, WebM, WMV, FLV, TS/M2TS, MPG, VOB, MXF, 3GP, OGV
  and many more. Codecs include H.264, HEVC/H.265 (incl. 10-bit/HDR), AV1, VP9, ProRes, DNxHD, MPEG-2/4,
  FFV1 and others. Playback uses libmpv/FFmpeg with GPU decoding (NVDEC/D3D11/DXVA2) and falls back
  to the CPU when needed.
- **Media browser:** starting Lyrelight on its own opens a searchable grid of all your videos with thumbnails,
  length and resolution. Scan the whole PC, or pick folders. Sort, search, browse by folder, resize the
  thumbnails, and see what you played recently. Opening a video file goes straight to the player. Point at a
  thumbnail and it runs through frames from the whole video; move along it to look around.
- **Movie mode** (`T`): full screen with nothing but the film. Controls fade in over the picture when the mouse moves
  and leave again by themselves.
- **Music** (`Ctrl+3`): a library for 100,000 songs and more, gapless and bit-perfect, with timed lyrics, filters, playlists and a
  signal path that shows everything that happens to the sound. Three looks: Library, Studio, and Stage, a world that moves to it.
- **Video queue:** line up videos in the media browser or the player; they play back to back.
- **Favourites and a watch list**, playlist files (M3U, PLS, XSPF), web links, DVDs and Blu-rays without copy protection.
- **Equalizer** (`Shift+E`) with ten bands and 622 presets, always on top, settings backup.
- **Screen saver:** when nothing plays, in movie mode when the queue has run out, and whenever you like (`Shift+S`).
- **Enhancements** (`E`): night mode, clearer voices, picture looks, smooth gradients, ambient glow, skipping intros and
  credits, a sleep timer, a mini player and more. All of it off until you choose it.
- **Settings** (`Ctrl+,`): every setting in one window, with a search.
- **Accessibility** (`Ctrl+U`): larger text and buttons, high contrast, caption styles, colour vision filters, mono
  sound, audio description, subtitles read aloud, full keyboard and screen reader use.
- **Continue watching:** videos start where you stopped them. The media browser shows how far you got, what you
  finished, and a *Continue watching* list. At the end of a video the next one in the list is offered.
- **Subtitles and audio tracks:** pick tracks by name, load or drop subtitle files, shift their timing, change their
  size.
- **Automatic captions:** Lyrelight can listen to a video and write its captions, on your PC with nothing uploaded.
  They appear while they're being made. Best in English and other widely spoken languages.
- **Picture quality:** frames are decoded bit-exact. There is no debanding, denoising or sharpening unless you switch
  it on for movie mode, and never in the editor or in exports.
  Upscaling uses EWA Lanczos with gamma-correct downscaling. At **1:1** each video pixel is one screen pixel.
- **Frame-by-frame scrubbing:**
  - `←`/`→` step one frame (hold to repeat). Backward stepping is exact too.
  - Right-drag on the video to jog frames.
  - Scroll over the seek bar to step frames.
  - Dragging the seek bar always lands on exact frames.
  - `J`/`K`/`L` shuttle.
- **Any speed:** type any value from 1 % to 10 000 % (e.g. 37.5 %). Audio pitch is kept natural.
  `[` `]` change speed by ±10 % and `Ctrl+[` `Ctrl+]` by ±1 %.
- **Fine detail viewing:**
  - Mouse-wheel zoom toward the cursor, up to 6400 %, and drag to pan.
  - **Pixel Peep** (`P`): nearest-neighbour zoom, a pixel grid, and the exact X/Y and RGB of the
    decoded source pixel under the cursor (pause to read RGB).
  - Lossless PNG frame grabs (`Ctrl+Shift+S`).
  - Media-info overlay (`Ctrl+I`).
- **Mini editor** (`Ctrl+E`), laid out like Resolve's Edit page:
  - Media pool with thumbnails.
  - Source viewer with In/Out marks (`I`/`O`). `F12` appends the marked range to the timeline and
    `F9` inserts it at the playhead.
  - Magnetic V1+A1 timeline with waveforms. Drag clips to reorder and drag edges to ripple-trim.
    `B` splits at the playhead (razor) and `Del` deletes with ripple. Undo/redo is available.
  - Inspector for per-clip **speed %**, volume, fade in/out, and colour (brightness, contrast,
    saturation, gamma, hue). Colour changes preview live. The export reproduces them to within
    ±2–3/255 of the preview.
  - `Tab` switches the viewer between Source and Timeline, so the edit plays back seamlessly.
  - Projects save as `.egproj`.
- **Export** (`Ctrl+M`):

  | Preset | What it is |
  |---|---|
  | Lossless — FFV1 + FLAC (.mkv) | Bit-exact archive (verified: decoded frames identical to source) |
  | Lossless — H.264 qp 0 + FLAC (.mkv) | Bit-exact, much smaller |
  | Lossless — stream copy (.mkv) | No re-encode at all. Cuts snap to keyframes and clip effects are ignored |
  | ProRes 422 HQ / 4444 XQ (.mov) | Edit-ready intermediates for Resolve / Premiere / FCP |
  | H.264 CRF 14, H.265 10-bit CRF 16, AV1, H.264 CRF 20 | High quality and sharing |

  Resolution and frame-rate conform are available, and you can view the exact FFmpeg command.
  `Ctrl+Shift+E` exports just the viewer's In→Out range.

## Installing

Download `Lyrelight-Setup-<version>.exe` from the
[latest release](https://github.com/Emmanuel-grams/lyrelight/releases/latest) and run it. The
installer isn't code-signed, so Windows SmartScreen may show "Windows protected your PC" the first
time: click **More info → Run anyway**. The installer:

- installs for the current user into `%LOCALAPPDATA%\Programs\Lyrelight` (an updated EG Player stays in its folder) with no admin prompt
  (choose "Install for all users" in the first dialog if you want Program Files instead);
- adds Start-menu and, optionally, desktop shortcuts, plus an *Apps & features* entry with a proper
  uninstaller;
- adds **Lyrelight to "Open with"** for 92 video and audio file types and registers it under
  *Settings → Apps → Default apps*;
- has an optional checkbox, **Make Lyrelight the default video player**. Windows only lets *you* change a
  default app, so after installing, Lyrelight opens its page in Windows Settings with a small guide beside it
  that ticks off each type as you set it. *Tools → Make Lyrelight the default player…* opens the same guide
  later. Types that no other app handles open with Lyrelight already;
- adds **Explorer thumbnails** for every file type whose default app is Lyrelight: a frame from the
  video, or the cover picture for audio. FFmpeg makes them, so formats Windows can't preview itself
  (FLV, MXF, HEVC, AV1…) get one too. File types that open with another app are left alone.

Uninstall from *Settings → Apps*. That removes the files and every "Open with" entry and keeps
your preferences.

## Updating

The status bar shows **v1.x.y · Check for updates** at the bottom right. Lyrelight also checks quietly
each time it starts. When a newer version exists, the button turns orange and reads
**↑ Update to x.y.z**. One click is all it takes: Lyrelight downloads the new installer from GitHub,
checks that Lyrelight's release key signed it, installs it, and closes and starts again as the new version by itself. The update
window shows how far the download is and can cancel it. *Help → Check for updates…* opens the same
window to look for a new version; there, **Download and install** does the same.

Updates come from this repository's
[GitHub Releases](https://github.com/Emmanuel-grams/lyrelight/releases), so every PC with Lyrelight
installed gets them. The **update source** can be changed in that dialog:

| Source | Example |
|---|---|
| A GitHub repository | `Emmanuel-grams/lyrelight` (the default). Uses the latest Release's `Lyrelight-Setup-<ver>.exe` |
| A folder (local or network share) | `D:\Claude Code\EG-Videoplayer\releases`, or any folder `release.ps1` wrote |
| A URL to a manifest | `https://example.com/lyrelight/latest.json` |

### Signed updates

Lyrelight installs an update only when **Lyrelight's release key** signed it. The key's private half is kept on the
maker's PC and in their backup, never on GitHub; every Lyrelight carries the public halves (`egplayer\update_keys.py`).
`release.ps1` signs each installer as it's made: the signature covers the version and the installer's SHA-256, and goes
beside it as `Lyrelight-Setup-<ver>.exe.sig` and into `latest.json`. Before installing, Lyrelight works out the SHA-256 of
what it downloaded and checks the signature against it, the version offered and its keys. Unsigned, signed by another
key, for another installer or for another version: the download is deleted and nothing is installed, so someone who
could publish on the GitHub page still couldn't make Lyrelight install anything, nor pass an old version off as new.

There are two keys: **main**, which signs every release, and **emergency**, kept only in the backup for if the main
one is lost. Both use ECDSA P-256 with SHA-256, done by Windows itself. Copies from before 2.5.3 don't check signatures:
their next update is installed as before, and from then on every update is checked. An installer you run yourself isn't
checked by Lyrelight; Windows and your antivirus judge it as before.

`tools\release_key.py` looks after the key: `new` makes both keys once (with a backup locked by a passphrase), `status`
says whether this PC can sign, `restore` brings a key from the backup to a new PC (or the emergency key in place of the
main one). The README.txt in the backup folder says the same.

Lyrelight isn't code-signed with a certificate Windows knows (the release key above is Lyrelight's own), so security
software treats each new version as an unknown program:

- **Antivirus may hold the installer back.** Avast's CyberCapture, for example, blocks new unsigned
  programs downloaded from the internet until it has analysed them. The update dialog then says the
  installer was blocked. Allow the file in your antivirus, or wait for its check to finish, and click
  **Download and install** again. Or click **Show installer** and run it yourself.
- **The first start after an update can take up to about a minute** while Microsoft Defender checks
  the new `Lyrelight.exe`. Later starts take about 1 s.

Signing the installer and the exe with a code-signing certificate removes both.

## Making a new version

```powershell
powershell -ExecutionPolicy Bypass -File release.ps1 -Version 1.2.0 -Notes "What changed"
```

This one command:

1. stamps the version into `egplayer\version.py` and builds `dist\Lyrelight\Lyrelight.exe`;
2. compiles `releases\Lyrelight-Setup-1.2.0.exe` with Inno Setup, signs it with the release key
   (`Lyrelight-Setup-1.2.0.exe.sig`) and writes `releases\latest.json` (version, SHA-256, signature, notes), keeping
   the newest two installers;
3. commits and pushes the code, tags it `v1.2.0`, and publishes a GitHub Release with the installer
   and its signature attached. The notes become the release notes shown in the update dialog.

It builds nothing unless this PC holds the release key (`tools\release_key.py status`).
Every installed copy offers the update the next time it starts. Publishing needs the GitHub CLI
signed in (`gh auth login --web`) with push access to the repository. Add `-LocalOnly` to build into
`releases\` without publishing anything.

## Running from source

```powershell
git clone https://github.com/Emmanuel-grams/lyrelight.git
cd lyrelight
powershell -ExecutionPolicy Bypass -File setup.ps1 -InstallerTools  # venv, libmpv, FFmpeg, whisper.cpp, Demucs, Inno Setup, gh, git
.venv\Scripts\pythonw.exe run.pyw [video file]
powershell -ExecutionPolicy Bypass -File build.ps1                  # just dist\Lyrelight\Lyrelight.exe
```

Lyrelight is written in EG Tessel, the EG apps' own typeface, free under the SIL Open Font License 1.1 with "EG Tessel"
as its Reserved Font Name. Its home is the *EG font family* project, not this source: `setup.ps1` and `build.ps1` copy
its six styles and its `OFL.txt` from that folder beside this one (or the folder `EG_FONTS` names) into `assets\fonts`,
and the installer carries them unchanged, with the licence also in `licenses\EG-Tessel-OFL.txt`. Only files that say
they're under the OFL are copied, and never without `OFL.txt`. Without them, Lyrelight uses Segoe UI.

A portable or source copy, with no installer, can add itself to *Open with* through
**Tools → Add "Open with Lyrelight" to Explorer**. The menu hides that item in installed copies,
because the installer already handles it.

## The media browser

It opens whenever Lyrelight starts without a video; the **Media browser** and **Player** tabs (`Ctrl+1`,
`Ctrl+2`) switch between the two, and the video pauses while you browse.

- **Scan this PC** looks on every internal and USB drive. It skips Windows, hidden folders, and videos that
  belong to a program or game. *Locations…* can include those.
- **Add folder…** (or drop a folder on the window) looks in that folder and everything inside it.
- Scanning is a separate low-priority process, so it doesn't slow playback. New and deleted videos are picked
  up at each start, or with `F5`. Videos on an unplugged drive come back with it.
- Online-only OneDrive files are listed but never downloaded just to make a thumbnail.

- Pointing at a thumbnail for a moment previews the video: 4 to 12 frames spread over its length, one mark for each
  along the bottom. Moving the pointer along the picture picks the frame. Previews are kept, so the next one is instant.
- The **star** on a thumbnail (`Ctrl+Shift+F`) keeps a video under *Favourites*. *Add to the watch list* (right-click or
  `Ctrl+Shift+W`) puts it under *Watch list*, which it leaves once you've watched it.
- A line along the bottom of a thumbnail shows how far you watched, a tick that you finished. Right-click to play
  from the beginning or to mark a video as watched.

The list, your positions and favourites are stored in `%LOCALAPPDATA%\EGPlayer`, named after its first name (`library.json`, `positions.json`,
`lists.json`) on this PC only, and removed on uninstall. *Playback → Continue videos where they were stopped* turns that off, and
*Forget where videos were stopped* clears it.

## Movie mode and the queue

Press `T`, or switch **Movie mode** on in the media browser so every video you open starts in it.

- **Controls** fade in when the mouse moves: play, 10 seconds back and forward, next, volume, speed, queue, sound and
  subtitles, full screen. Pointing at the seek bar shows a picture of that moment. The back arrow returns to your
  videos, `Esc` to the normal player.
- **They go** two seconds after the mouse stops, wherever it rests, or at once with a click on empty space beside them. The bar
  of the normal player does the same in full screen.
- **Click** the film to pause, double-click or `F` for a window. `←`/`→` skip 10 seconds, the wheel changes the volume.
- It opens from black with the film's title, and goes through black from one queued video to the next.
- Paused for a moment, the picture dims and shows the title, what's left, and when it will end.

Full screen works on every page: `F11` or the button at the right end of the tabs, which takes you back, too. The tabs stay there
in the media browser and the Music tab; over a film both buttons come and go with the bar.

Full screen is **borderless**: an ordinary window without a frame, so the monitor's signal is never interrupted.
*View → Full screen type → Exclusive* lets the graphics driver take the screen over instead, which makes some monitors
go black for a couple of seconds.

**The queue:** point at a thumbnail and press **+**, or right-click one or several videos (`Ctrl`/`Shift` selects more)
for *Play next*, *Add to the queue* or *Play these in a row*. `Q` slides the queue in over the video: click to jump,
drag to reorder, drop files to add, shuffle, repeat all or one, clear. Queued videos follow each other straight away.
Without a queue, a card offers the next video of the list you were in. The queue is kept between sessions.

## Playlists, web links and discs

- **Playlist files** (`.m3u8`, `.m3u`, `.pls`, `.xspf`): open or drop one, and its videos become the queue. The queue panel
  adds a playlist to the queue and saves the queue as one. Entries that aren't there, and anything that isn't a video, are
  left out. A playlist can't name folders on other computers (except its own), so opening one never makes Windows sign
  in somewhere.
- **Web links** (`Ctrl+Shift+L`, or drop one): `https`, `http`, `rtsp` and `rtmp` addresses of a video or stream. Certificates
  are checked. A file from the web can't open files on this PC, and no other program is started, so pages such as YouTube's
  don't work. Links can be favourites and in the queue; they can't be edited, and nothing is made for them in the background.
- **DVD and Blu-ray** (*File → Open disc*): a disc in a drive, its folder (`VIDEO_TS`, `BDMV`) or an ISO image. The longest
  title plays; *Playback → Titles on the disc* has the others. Chapters, languages and subtitles work as usual, menus don't.
  Copy-protected discs are recognised and not opened. Every disc is tried in a separate process first, because the
  libraries that read discs can crash on damaged ones.

## Equalizer

*Audio → Equalizer…* or `Shift+E`: ten bands of ±12 dB, 622 presets in groups with a search field, and your own settings under
a name. It works for every video in the player and in movie mode; the editor and exports keep the original sound. Unless you
switch it off, everything is turned down as far as needed so raised bands don't distort.

Every preset says where it comes from:

- **Published curves** (35), fitted to the ten bands: equal-loudness contours for quiet listening (ISO 226), the cinema X-curve
  (SMPTE ST 202) and the Academy curve of old films (SMPTE ST 214), record, tape, FM and CD time constants, the Speech
  Intelligibility Index, NAL-R gains, Harman's listener preference. Where ten bands of ±12 dB can't follow a curve all the
  way, the preset goes as far as they reach.
- **Headphones** (299): [AutoEq](https://github.com/jaakkopasanen/AutoEq)'s ten-band settings, from measurements by oratory1990,
  crinacle, RTINGS and others, for the Harman target (MIT licence).
- **Mixing practice** (287): speech, films and TV, games, music, rooms and speakers, repairing recordings, old media. These are
  set by hand and meant to be adjusted.

The presets under *Hearing* are not a hearing aid and no medical advice. `tools/make_eq_presets.py` writes them all.

## Enhancements

Press `E`, or the slider button in movie mode. Sound and picture changes work in movie mode only, unless *Use these in the
normal player too* is on. The editor and exports are never touched. Nothing is on at first except the skip buttons,
subtitles when you need them, "Are you still watching?", keeping the queue, media controls and deinterlacing of
interlaced videos.

- **Sound:** night mode evens out loud and quiet, clearer voices lift speech over music and effects (the centre channel
  of a surround track, or what both sides of a stereo track share), softer stereo for headphones, choice of output,
  surround sound passed untouched to a receiver.
- **Picture:** looks (Original, Cinema, Bright room, Night, Old video) or your own brightness, contrast, colour, shadows and
  warmth; smooth gradients; sharpening; film grain; three ways to show HDR films on an ordinary screen; filling the
  screen or cutting off black bars that are part of the video; ambient glow, which puts the film's colours into the black
  bars.
- **Smoother motion** is experimental: *Match* fits the film to the screen's refresh rate, *Smooth* also blends frames. It
  switches itself off when the screen can't keep up. No frames are made up.
- **Skip intro / skip credits** (`S`): a button or automatic. Found by the video's chapters, or, for episodes of a series in
  one folder, by comparing their sound on this PC. Credits lead to the next video.
- **Comfort:** sleep timer (15 to 60 minutes or the end of the video), dimming of the other monitors, "Are you still
  watching?" after 3 videos and 90 minutes, subtitles for a moment after skipping back and while muted.
- **Mini player** (`W`): a small window that stays above the others. Drag to move, drag a corner to resize. From the normal
  player too, with the button beside the movie mode one; it goes back to where it came from.
- **Chapters** get a button and marks on the seek bar. `0` to `9` jump to 0 to 90 %.
- **Media keys**, headset buttons and Windows' own media controls (volume menu, lock screen): play, pause, stop (pauses and
  keeps your place), next and previous video, skip and seek, with the video's title and picture. Can be switched off.

## Music

The third tab (`Ctrl+3`). It reads the folders you choose (at first Windows' Music folder), or the whole PC. Looking for music only
reads files: they're changed only when you save in the tag editor, and never moved or uploaded.

- **Scan this PC** finds every sound on every internal and USB drive: in hidden folders, programs, games and Windows, too, in about 120
  kinds of files (what the tag reader doesn't know, FFmpeg is asked about), and those that are only online, by their names. Only the
  recycle bin and copies of the same files (WinSxS, Avast's sandbox) are left out; *Locations…* can leave out programs, games, hidden folders and
  Windows. Afterwards the whole PC is looked through every 12 hours, and folders with sounds whenever the tab is opened first. *Stop*
  keeps what was found.
- **Only music:** a sound file shorter than 59 seconds isn't in the library at all, wherever it is (sound effects are for another
  program). A track of a CUE sheet counts as part of its long file. *Settings → Music → Short sounds* sets the length (5 seconds to
  5 minutes) or turns the rule off; what was left out comes back with the next scan, with its stars and plays.
- **Alike names together:** albums whose names (with their artist's) are at least 85 % alike are one album, and so are folders side by
  side whose names are: the same song in several osu! folders, an album under two spellings. In every look: the Library's albums and
  folders, Studio's columns, the Stage's map and folders. Each song keeps its own album underneath, so *Settings → Music → Alike names*
  can change how alike (60 to 100 %) or turn it off, and everything is as it was.
- **Lone songs by where they came from:** an album of fewer than 3 songs isn't one of its own. Its songs join the others from the
  nearest folder above that gathers at least 3 of them: osu!'s Songs folder becomes one album, "osu! Songs", instead of hundreds of
  one-song albums, and so does a game's soundtrack folder. What nothing gathers is one album, Singles. A folder whose folders are mostly
  such songs is listed flat, with its songs and without the folders in it; on the Stage it opens straight into its songs, by artist.
  *Settings → Music → Lone songs* sets the size (2 to 20 songs) or turns it off. Shuffling by album, AutoMix and album loudness
  still go by each song's own album there, so two songs from different small albums aren't taken for one album's.
- **Sounds:** what such a scan finds that has no album, belongs to a program or game and names no artist gets a section of its own, so
  it isn't among the songs, artists and genres. In folders you add yourself, everything is a song.
- **Search** looks only through what's chosen: the folder with what's in it, the album that's open, the playlist, the artist. The box says
  what it is. A song is found by everyone it names, too: the soloist, the conductor, the producer.
- **Classical music:** *Works* lists each work under its composer; a work opens with every recording of it, each one's movements in
  order (by the movement's number, whatever the tracks are numbered). Composer, work, movement (its name, number and how many),
  conductor, lyricist and the performers with their instruments are read from the tags of MP3, FLAC, Ogg, Opus, MP4 and APE files
  (and what WMA has of them), as Picard and iTunes write them. A title like "Symphony No. 5 in C minor, Op. 67: I. Allegro con
  brio" gives the work and movement, if the song names a composer and its file names no work; *Settings → Music → Works from
  titles* turns that off.
- **Credits:** *People* lists everyone the songs name but their artists, with what they did: played the cello, sang, wrote the words,
  conducted, arranged, produced, mixed. Someone opens with every album or song they're on, as an artist too, and the number of each.
  *Properties* names everyone in a song.
- **Each song once:** a song that's here more than once, 1:1, is listed once: the better copy (lossless, then more bits, a higher rate,
  a higher bit rate), where the first of them was, with *+1* beside its title. A click on it (or `→` and `←`, `Space` in an album;
  on the Stage, the +1 of the song in the middle, or its menu) shows the others under it, each a song like any other, to play or
  right-click, and saying where it is. An album's song count counts it once. 1:1 is the very same title by the same artist
  (letter case aside), the very same waveform, or the same size and length. What's played or queued has each song once, too.
  *Settings → Music → Songs that are here twice* chooses which of the three count, or lists every copy as before. Nothing is deleted.
- **Duplicates** (under *By themselves*, like the next one): songs of the same name by the same artist that last as long within 3
  seconds, side by side; the better copy first. Every copy is listed here, and in playlists you made yourself. Nothing is deleted.
- **Albums missing songs:** albums whose songs' numbers have gaps, or fewer than the files say there are ("5 of 12"). The album's panel
  says which numbers: "Missing: 4, 7". A second disc numbered on from the first (13, 14, …) is whole.
- **Enhancements** (`E`): 373 of them in 20 kinds, made out of 44 processors of our own (`shell/egfx.h`): bass, treble, tone, voice, stems, clarity,
  warmth, punch, loudness, stereo, headphones, loudspeakers, 34 rooms, echoes, movement, old machines, repair, pitch, strange ones, and
  surroundings such as rain. Up to 24 at once, in any order, each with its settings; 40 sets to begin with, and your own. *Without* held
  down compares, *Same loudness* keeps the level while comparing. What they cost and how late they make the sound is said.
- **Remaster** (first among the enhancements, on unless you take it off): each song is listened to once, in the background, and
  only what's wrong with it is mended: clicks and crackle, mains hum, hiss, rumble and offset, a side that's silent, out of phase
  or too loud, muddy or dull sound, harsh "s" sounds, very uneven loudness. Its card says what it did to the song playing. Each
  rule has its cut-off and an off switch in *Settings → Music*; *Export as you hear it* keeps it.
- **Stems** (among the enhancements, under *Stems*: Stems, No vocals, Vocals alone, No drums, No bass): a song split into vocals,
  drums, bass and the rest by Demucs (Meta's htdemucs, through demucs.cpp), on this PC, and each part played as loud as you set
  it, or not at all. A song is split the first time it plays with one of them on, by a process of its own at low priority, and
  plays as it is until then; the next song is split while this one plays. A 4-minute song takes about a minute with half of a
  24-thread processor, and 1 GB of memory meanwhile (demucs.cpp as it comes took six and a half minutes and 11 GB; our copy
  does the same sums in another order and matches it to 100 dB). The stems are kept, about 50 MB a song, up to 5 GB unless you
  change it, the songs not played for longest going first. Its rules are in *Settings → Music*; *Export as you hear it* keeps
  the stems of a song that has them.
- **Processors** (`Ctrl+Shift+R`, *Processors…* among the enhancements, or the button in Studio): the engineer's view of the same
  chain. Every processor with its real settings in their units: a parametric equalizer of ten bands in natural phase or linear phase
  (three lengths); a compressor with the soft knee and smooth detector of Giannoulis, Massberg and Reiss, look-ahead, peaks or RMS,
  a side-chain filter and a most it may take away; a limiter that never goes over its ceiling, between the samples too if asked
  (4, 8 or 16 times as many); gate, dynamic band, multiband compressor and 40 more. Curves to drag (the equalizer's bands, a
  compressor's threshold and ratio, a limiter's corner), or to move with the keys; how much each one takes away, now and over six
  seconds, and where the music sits on its curve; how late each one is, and the whole chain (the time shown makes up for it). Each
  works on left and right, the middle, the sides, one side, or middle and sides apart; *Only what it changes* (Δ) lets you hear the
  difference it makes. Saturation, the exciter and overtones choose how many more samples to work with. Undo and redo (`Ctrl+Z`,
  `Ctrl+Y`); chains saved as sets, or as files to share. An enhancement can be *unpacked* into the processors it's made of, and
  sounds the same (all 367 checked). Each curve is drawn from its formulas, and measured from the processor in the engine beside
  it: the equalizer agrees within 0.001 dB, the compressor and gate within 0.01 dB. Measured, not listened to: nobody else has
  checked them by ear.

- **Sound:** a small engine of its own (`shell/egaudio.c`). With nothing switched on, every sample goes to the device's buffer as it
  was in the file, and one song follows another without a sample too many. Output through Windows' mixer, *exclusive* past
  it, or **ASIO** with the driver of your sound device: which of its outputs take left and right, the buffer's size, how late the
  sound is (the driver's own figure), the driver's own settings. Exclusive and ASIO take each song's rate where the device has it
  (ASIO otherwise a multiple of it, such as 88.2 kHz for 44.1), or keep the device's own and convert the song. The rest is worked out in 64 bits: equalizer, parametric filters (files of AutoEq,
  Equalizer APO or REW, for each output on its own), loudness (ReplayGain, or measured once a song has been played), crossfeed for headphones, balance, mono, speed and pitch, overlapping songs. A peak guard, on every song, keeps what you change from
  distorting and catches songs whose own peaks go over (where nothing does, the sound is left as it is), and says what it did; switched off, what goes over is counted. Dither to the device's bits (none, TPDF, or shaped away
  from 1–6 kHz) and the converter's quality (FFmpeg's own, or soxr at 20, 28 or 33 bits) are yours to choose. *Music → Sound*, the
  sliders in the bar, or Settings.
  ASIO was built and tested against a pretend driver of our own (every kind of sample a driver may want, bit for bit; resets, rate
  changes and overloads; 24 hours of music at 50 times the speed with no dropout), not on a real device.
- **Even volume** (*Music → Sound*, or *Settings → Music → Even volume*): every song as loud as the others, as Spotify does it, so the
  volume stays where you put it from one song to the next. *Volume level* is Loud (−11 LUFS), Normal (−14) or Quiet (−19), by what
  was measured on this PC (ITU-R BS.1770) or the songs' ReplayGain tags. A song that's too loud is turned down; one that's too soft
  is turned up only as far as its peaks stay under −1 dBTP, except at Loud with the peak guard on, which catches what goes over
  (Spotify's Loud has a limiter for that). *Song by song*, *album by album* (an album's quiet songs stay quieter than its loud ones;
  an album measured here counts once all its songs are), or *by itself*: album by album while an album plays through in order,
  otherwise song by song. A song not measured yet plays as it is. The signal path says what was done, e.g. "+2.5 dB, the album to
  Normal (−14 LUFS), lifted only as far as its peaks allow".
- **Monitor section** (`Ctrl+Shift+M`, or the Monitor button in Studio): the level in dB, calibrated with pink noise at −20 dBFS
  (AES17) for each speaker or both, so it reads in dB SPL where you sit; back to the reference level with `R`; dim (`Ctrl+Shift+D`,
  by 10 to 30 dB) and silent; mono, the sides alone, the left or the right alone in both speakers; left and right exchanged, either
  one turned over. For listening only: the meters, the analyzer and an export take the music as it is.
- **Signal path:** the button in the bar says what happens to the sound and shows every step: gold is untouched, blue changed by
  you, grey made smaller. In Studio, and in Studio's Now playing, it folds away with a click on its title, and says in one line what happens.
- **Damaged files:** every song is decoded in a process of its own. One that can't be read is said, and left out.
- **Library:** MP3, FLAC, ALAC, AAC, Opus, Vorbis, WAV, AIFF, APE, WavPack, TTA, Musepack, WMA, DSD and others; several artists, discs,
  compilations, editions, CUE sheets, covers in the file or the folder. Albums, artists, songs, genres, composers, folders.
- **Filters** in the search box: words search everywhere, and `format is lossless and rating at least 3`, `year 1990..1999`,
  `not played` or `added within 30 days` work, with *and*, *or*, *not* and brackets. *Save as playlist* makes one that fills itself.
- **Lyrics** from the tags, or an `.lrc` or `.txt` file beside the song, timed by line or by word. A click on a line goes there.
- **Lyrics by listening** (right-click the lyrics, or songs): whisper, the speech engine captions use, listens on this PC and writes
  the words it hears, or times the lyrics there are, line by line and word by word. What it makes is a draft, marked as one and kept
  in Lyrelight's own folder: the song isn't changed until you *Save beside the song as .lrc*. A translation line in English, under
  each line, for songs in another language (the Fast and Balanced models translate). On test songs (speech synthesis over music, at
  known times) the Balanced model got 2.6 % of the words wrong and put every line within 0.2 s of where it's sung; with the voice
  slowed, wavering, echoed and 6 dB under the music, 6 % and 0.2 s. That is speech, not singing: real singing comes out worse.
- **Karaoke** (*Music → Sound*, the lyrics' menu, or Settings): the voice in the middle of the stereo turned down, between 100 Hz
  (80 or 150 if you like) and 8 kHz. On the test songs a voice went down 16 to 22 dB, the music 6 to 8 dB, its bass about 1 dB.
  A voice that isn't in the middle stays. Off, the sound is as it was, bit for bit.
- **Tempo, key and likeness:** each song is listened to once, on this PC, while the PC is idle (5 minutes, adjustable; not on
  battery), for its tempo, beats and downbeats, key, how lively it is and what it sounds like, with measurements of our own.
  Against 96 generated songs with known answers: the tempo right 77 % of the time and right but for twice or half 100 %, the beats
  found with an F-measure of 0.92, the key 0.93 (MIREX's score), 97 % of downbeats right. Music where the tempo could be read
  either way (drum and bass, ballads) is often given half or twice the tempo.
- **Song radio** (right-click songs, or *Music → Shuffle and radio*): songs like these, like them but calmer or livelier, or a path
  from one song to another in twelve steps; an artist not twice in a row. *When the queue ends*, it can go on with songs like the
  last ones. Shuffle by song, by album (each album whole, in order) or by artist (each as often). The Stage's map can go from calm
  to lively.
- **More ways to shuffle** (right-click a shuffle button, or *Music → Shuffle and radio*): every song on this PC; chosen albums;
  or within chosen artists, genres, folders, playlists or decades, or within what's open. A window lists them, with covers and a
  search box: tick as many as you like, from more than one list, then *Play shuffled* (in place of the queue) or *Add to the queue*
  (after it, the queue as it was). The songs are shuffled as Shuffle is set, by song, album or artist, and Shuffle is turned on. A
  big shuffle goes into the queue 2,000 songs at a time, and 500 more each time the queue comes to its end, so every song comes
  once before any comes again, also with *Repeat* on.
- **Surprise me** (`Ctrl+Shift+J`, the shuffle buttons' menu, the icon by the clock, Settings): one song from anywhere on this PC,
  played now; the queue goes on after it as it was. *Settings → Music → Surprise me* picks from any song, one not heard this week
  (as it comes), one not heard this month, or one never played; where none is left that way, the next looser way, and it says so.
- **Never play by itself** (right-click songs, or the song in the bar): such a song plays only when you choose it: a double-click,
  *Play*, adding it alone to the queue, or opening its file. Playing an album, a folder or a playlist, shuffling, Surprise me, song
  radio, *When the queue ends* and adding several songs to the queue leave it out, and marking it takes it out of what's coming. A
  small mark beside its title says so; the same menu takes it back. *By themselves → Played only when chosen* lists them.
- **AutoMix** (*Music → Sound*, or Settings): one song into the next on the beat. The song going out is made a little faster or
  slower (up to 2 to 8 %, as you choose) to meet the next one's tempo, the next one is never changed, and a downbeat of the one falls
  on a downbeat of the other, over 2, 4 or 8 bars. Not between songs that follow each other on an album, and not where the beats
  don't hold steady: then the usual change. Each song's beats are put on a steady curve of their own first, so one beat found a
  little early or late doesn't move the change. Rendered 171 times between random generated songs (2 to 8 bars, up to 6 and 8 %)
  with click tracks on the true beats: every beat within 20 ms of the other song's, the median 2 ms, the worst 17 ms. Between random
  songs about one change in eight can be made at 6 %, one in six at 8 %.
- **Listening diary** (`Ctrl+Shift+Y`): a day, a week, a month or a year of what you listened to: time, plays, songs, artists,
  what was new to you; the songs, artists, albums and genres most played; by the hour, the day or the month; every play, to play
  again; and the year in review. It stays on this PC: nothing is sent to ListenBrainz, Last.fm or anyone. *Forget this…* takes a
  day, week, month or year out of it.
- **Audio CDs** (*Music → Audio CD*): what's on the disc, played from the drive (each track is read into a file first, a few seconds
  at the drive's full speed, the next while one plays), and copied to files in any format of the converter's. Copying reads every
  part twice, with the drive's cache emptied between, and again where the two readings differ (*Settings → Music → Audio CDs*: off
  reads once). Every drive reads a few samples early or late; its *read offset* is set there and taken back, so a copy is the disc
  as it was made. Switched on in *Settings → Online*, a copy is compared with the copies other people made of the same disc in the
  CUETools database (CTDB, public domain: only the disc's table of contents is sent), which also finds the disc's names; if it
  matches them moved by some samples, Lyrelight says by how much and sets the offset with one click. AccurateRip isn't used: it
  lets in only programs it has agreed to. Never decrypted (audio CDs have nothing to decrypt). Built and tested against a pretend
  drive and a fake database: the PC this was made on has no CD drive.
- **Convert** (*Music → Convert*, or right-click songs): songs into FLAC, Apple Lossless, WavPack, WAV, AIFF, MP3, AAC, Opus or Ogg
  Vorbis, a few at a time, with tags and cover, named by a pattern. Lossless to lossless is exact, and each copy is checked against
  what it came from, decoded, to the sample; where a format can't hold the samples as they are, the song is left out and the reason
  given. *Split into files* (right-click songs of a CUE sheet) cuts them into files of their own, at their sample, so they join to
  the whole again.
  Originals are never changed, moved or removed.
- **Audiobooks** (`Ctrl+Shift+B`): kept apart from the music, never among the songs, albums, shuffles, song radio or Surprise me.
  An .m4b file, a song whose genre is Audiobook (in other languages too) or anything in a folder called Audiobooks is one, each
  rule with an off switch in Settings; right-click songs to make a folder one, or not. Each book goes on where it was left, a few
  seconds back (adjustable, or off), at a speed of its own (0.75 to 2×; the music keeps its own), chapter by chapter where its file
  names chapters; back and forward by 30 seconds, a sleep timer, finished once its end has been heard.
- **Time the lyrics by tapping** (right-click songs, or the lyrics' menu, where songs without lyrics have *Write and time the
  lyrics*): the song plays and you press `Space` as each line
  begins, or, with *Word by word*, as each word does, for lyrics that light up word by word. A tap counts a little early (the time
  it takes to react: 0.15 s, adjustable); `Backspace` takes the last one back and plays from a little before it; a line moves by a
  tenth of a second with the arrows; *Slower while timing* plays at 0.75×. What you tap is kept in Lyrelight, before any other
  lyrics the song has, and can be saved beside the song as an .lrc file, with each word's time where they were tapped.
- **Alarm clock** (*Music → Alarm clock*): music at a time, once or on chosen days, rising from silence over a few minutes, with
  Snooze (9 minutes, adjustable) and Stop on a card. It rings while Lyrelight runs, in the notification area too, and can wake the
  PC from sleep where Windows allows wake timers (off unless you switch it on). The **sleep timer** (the sound menu, or the
  Audiobooks window) fades the music out and pauses it, after 15 minutes to 1½ hours or at the end of the song or chapter.
- **Visuals** (`Ctrl+Shift+V`, *Music → Visuals*): pictures moved by the music, in a window or across the screen (`F11`). Lyrelight's
  own Bars, Wave, Rings (around the cover) and Stereo, light on the processor and calmer with less motion (Accessibility); and **MilkDrop**,
  drawn by projectM from 9,795 presets made by MilkDrop's users over twenty years (Cream of the Crop). `→` and `←` change the
  preset, `K` keeps it, `Delete` hides it for good; it changes by itself every 20 seconds (5 seconds to 2 minutes, or never, in
  Settings), choosing among kinds of preset if you like. It asks before it starts the first time, as some presets flash, and dims
  flashing as the flash guard does unless you switch that off; a preset that fails is noted and never chosen again, and never
  stops the music. The presets have no licence (see *Licence* below).
- **A folder as a zip**: right-click a folder (the Library's list of folders, or the Stage's map) and choose *Export as a zip*,
  then where the zip goes. Every song in the folder and its subfolders is exported as the Export window is set (format,
  loudness, enhancements, tags, names), one at a time and straight into the zip, so it needs room for only one song beside it;
  or, as chosen in *Settings → Music*, the files go in as they are, with their covers and lyrics. Subfolders stay subfolders.
  It works in the background, with a strip at the bottom showing how far it is and a Stop button; the zip has a name of its own
  until it's whole, and nothing is left behind when it's stopped.
- **Copy to a phone or USB** (*Music → Copy to a phone or USB*, or right-click songs): songs, liked songs and playlists onto a USB
  drive, a memory card, a phone or any folder, as they are where it plays them (everything, a phone's usual formats, a car's, or MP3
  only) and converted where it doesn't, lossless songs made smaller if you like, named by a pattern, the playlists as .m3u8 too.
  Nothing is copied twice: a hidden record there says what each file came from. Every copy is checked: read back and compared byte
  for byte, or, if it was converted, played through to its end. Only songs Lyrelight copied there are ever removed (when you ask),
  never anything else; a file that's there and isn't in the record is never written over. Names keep to what FAT32 and phones
  allow, and a file over 4 GB isn't put on a FAT32 drive. Phones that connect as MTP (most Android phones) are copied to by
  Windows itself; nothing on a phone is replaced or removed. Tested with folders standing in for drives; untested on a phone: the
  PC this was made on has none.
- **Your own server** (*Music → Your own server*): the albums, artists and playlists on your Jellyfin or OpenSubsonic server
  (Navidrome, Gonic, Airsonic…), searched and played with everything else here: the queue, the enhancements, the sound. Nothing is
  asked of any server until you add one. Your password goes to the server once and isn't kept: the key it gives for it is, in
  Windows' Credential Manager; an address that's plain http and not on your own network is warned about. Songs are fetched whole,
  as they are on the server (never converted), before they play, the next while one plays; *Settings → Music → Your own server*
  keeps up to 2 GB of them on this PC (1 to 50 GB, or only what's playing), the ones played longest ago going first. A song heard
  to its half, or four minutes, is told to the server as played, as its own apps do (off in Settings); it isn't counted here.
  Tested against fake servers: the PC this was made on has none to try.
- **Liked songs:** a song with the heart (or *Favourite* on songs you right-click) is in an album of its own, *Liked songs*, first
  among the albums in the Library and in Studio, and among the albums to shuffle. It plays, searches and shuffles like any other album.
- **The song in the bar:** a click on its title goes to it in the look you're in: its album opens with it chosen (its folder, if it
  has no album). A click on the artist goes to the artist. Right-click either for the menu the songs have.
- Ratings, playlists (M3U in and out), a queue that's kept, shuffle that keeps an artist's songs apart, a mini player,
  media keys.
- **Three looks** (`Ctrl+Alt+1` to `3`, or the switch at the right of the tabs). The song, the search and the chosen album stay.
  - **Library:** covers in a grid; an album opens in its place. Folders as a tree at the left, as in the media browser. Now playing (`T`)
    has the lyrics over the cover's colours.
  - **Studio:** columns, a table you arrange, the filter as text, levels, spectrum, waveform, signal path, and everything about the
    file that plays: some 50 details, what was measured in its sound, all its tags, and a picture of its frequencies you can click.
    *More* in the bar (`T`) opens everything about the song playing: its waveform to zoom into, spectrum, equalizer, lyrics,
    signal path, levels and what's next; lit while it's open, it takes you back.
    *Signal path* and *About the file* fold away with a click on their titles, and say in one line what they hold. The search finds
    songs and albums (an album's name finds its songs), songs only, or albums only: the choice is beside the box.
    **Loudness and levels**, by ITU-R BS.1770-4 and EBU R 128: momentary, short-term, integrated, loudness range and true peak
    (four times oversampled), against a target (−14 for streaming, −16, −23 for broadcast, −24, your own); the levels of left
    and right on EBU +9 or +18, K-20, K-14, K-12, VU or PPM; clips and overs counted until you start anew (shortened, such as
    126k, where the column is narrow, the whole numbers in its tooltip); balance, correlation
    overall and in each octave; the short-term loudness over the song. Measured as the file is decoded, after the enhancements,
    or at the output; anew with each song or across them; it can be paused. It passes the test signals of EBU Tech 3341
    (cases 1–5 and 9–19) and Tech 3342 (cases 1–4); nobody has certified it.
    **Analyzer** (`Ctrl+Shift+A`, or the button beside the meters), a window of its own for any screen: the spectrum with
    2,048 to 65,536 points, Hann, Blackman-Harris or flat-top window, averaging, a slope of 3 or 4.5 dB an octave, held peaks,
    left and right together or apart, the middle or the sides, and a reference curve from any song or from the curve as it is,
    at the same loudness if you like; a spectrogram; the phase between left and right at each frequency, with a goniometer; and a
    histogram of the levels with the crest factor. A full-scale sine reads 0 dB: with the flat-top window tones read within
    0.03 dB at their line, at every size.
    **Compare and take notes** (`Ctrl+Shift+C`, the Compare button, or *Compare these* on songs you right-click): up to four
    versions (A to D) in memory, switched with `1` to `4` at the same place or each at its own, in a crossfade of 8 ms that
    begins with the next buffer; each turned down to the quietest one's loudness (EBU R 128), and lined up with A to the sample,
    or moved by a millisecond or a sample. The waveform zooms down to single samples; drag over it for a stretch to loop with
    exact edges. Notes at a moment (`N`) or about a stretch (`R`) stay with each file and can be copied, saved as text or CSV, or
    printed. A blind test (ABX) says how likely your score would be by guessing.
    **Export and check** (`Ctrl+Shift+X`, the Deliver button, or *Export as you hear it* on songs you right-click): songs as you
    hear them (equalizer, parametric filters, enhancements, loudness matching; balance, mono and crossfeed if you like), faster
    than they play, as WAV, FLAC, AIFF, MP3, AAC or Opus, at the rate and bits you choose, with TPDF or shaped dither; or to a
    loudness target with a true-peak ceiling, turned down or limited (at four times the rate), one gain for an album if asked.
    Tags, cover and ISRC are kept; WAV can be Broadcast WAV and carry your notes as cue points; names follow a pattern.
    Originals are never overwritten, unless you ask, and then each is kept beside it first. An export and what you hear are the
    same to the sample. *Check files* looks at files or whole folders for clipping, dropouts, clicks, DC offset, silence at the
    ends, opposite phases, what mono loses, bits that aren't used, lossless files made from lossy ones and files made from a lower
    rate, and against a profile (streaming, Apple Music, EBU R 128, ATSC A/85, CD master); the report can be saved as CSV or PDF
    with your name on it.
  - **Stage:** a map of your albums over the screen saver's world: a panel for each folder or genre, with a picture of what's in it. A click on a folder opens its songs: the chosen one large on a line that stays, the others glide past it (wheel, touchpad, arrows, dragging), folders in it to the right, the way back to the left. A click on an album takes the camera to one
    of 16 angles, the lights take its colour, and its cover flies into the card. Now playing
    takes the whole window: pillars follow the spectrum, strings sound with the notes, fog breathes with the bass, and the angle
    changes with each song and beat. Controls go as in movie mode.
- A video pauses the music; back on the Music tab it goes on. Opening songs from Explorer leads here.

Not in it: lyrics from the web, scrobbling (ListenBrainz, Last.fm), podcasts, Spotify and SoundCloud. Ratings and playlists aren't part
of the settings backup.

### Tag editor

`Ctrl+Shift+T`, *Music → Edit tags…*, or *Edit tags…* on songs you right-click (not on the songs of a CUE sheet).

- **One song or thousands:** the list of files at the left, the fields of those chosen at the right. A field that's the same in all
  shows it; one that isn't says "(different in each)" and stays as it is in each unless you type. What's waiting to be saved is bold
  and orange; ↺ beside a field keeps it as it was. Title, artists, album, numbers, year, genre, composer, lyricist, conductor,
  performers ("Name (instrument)", one a line), work, movement, comment, lyrics, BPM, key, MusicBrainz ids, and the cover (choose,
  paste, remove). A field a kind of file can't have is greyed.
- **Tools:** tags from file names (`%artist% - %title%`, with a preview of how many fit), file names from tags (lyrics files beside a
  song go with it), find and replace (in one field or every text field, as words or a regular expression), and numbering tracks in the
  order shown.
- **Save** (`Ctrl+S`) writes each file as a copy beside it, writes the tags into the copy, reads it back and checks that the tags
  are what was asked for, that the sound is as long as before, and that the old file can be made again from the new one; only then
  does it put the copy in the file's place. A power cut, a full disk or a crash at any moment
  leaves every file as it was or as written, never half of each; the next start finishes or undoes what was under way. The song
  that's playing is let go, written, and goes on from where it was. Ratings, plays, playlists and notes follow a file to its new name.
- **History:** every save can be undone, to the byte, even after a restart; an undo can be done again. A file changed elsewhere since
  isn't touched. What's kept costs about as much as the tags that changed; *Settings → Music → Tag changes* lets go of it after a
  number of days (7 to 365), or never.
- **Look up online…** (off until *Settings → Music → Online* switches it on, and asked each time): finds the album on MusicBrainz by
  its name and artist, matches each file to a track by its number, name and length (and says how sure), and fills in names,
  numbers, year, composer, work, conductor, performers, MusicBrainz ids and the cover from the Cover Art Archive, for you to look at
  and save. With an AcoustID key of your own it can also recognise a song by its sound. What's sent is said in the window: the album's
  name and artist, or a song's fingerprint and length; Lyrelight names itself (its name, version and this project's page) and nothing
  about you. MusicBrainz is asked at most once a second, AcoustID three times; answers are kept a while, so asking again costs nothing.

## Menus

Every menu (File, Edit, Playback, Audio, Subtitles, View, Tools, Music, Help) is behind **☰** at the start of the tabs. `Alt` by
itself or `F10` opens it from the keyboard, and `Alt` with a menu's letter opens that menu at once (`Alt+F`: File), as a menu bar
would.

## Settings

*Tools → Settings…*, `Ctrl+,` or the **Settings** button at the right end of the tabs: every setting in one window, with a search
box. Pages: General (startup intro, starting with Windows, closing to the notification area, updates, above other windows,
animations, media keys, default player, backup), Videos, Picture, Sound,
Subtitles and captions, Music (where to look, look, where it plays, loudness, overlap, balance, short sounds, alike names, lone
songs, works from titles, tag changes, online), Media browser (where to look,
picture size), Screen saver, and the five Accessibility pages (`Ctrl+U` opens them). Every change counts at once. The menus and
the enhancements panel change the same settings, and the window follows them.

**Animations** (*Settings → General*): pages fade in as they come up, panels slide in from their edge, menus and lists drop into
place, the line under the tabs slides along and the mouse wheel glides lists and pages. Nothing waits for them: a key, a click or
the wheel finishes whatever is still moving. *Like Windows* follows Windows' animation effects; *Off* is the same as *Less motion*
under Accessibility. Speed: slower, usual or quicker; smooth scrolling can be switched off by itself.

## On top, and settings backup

- *View → Keep on top*: off, while a video plays, or always. Full screen isn't affected; the mini player is always on top.
- *Tools → Back up settings…* writes settings, places, favourites and the queue to a file; *Restore settings…* takes the parts
  you choose from one. A file can't change where updates come from or where things are saved, and can't add folders on other
  computers.

## One Lyrelight

Lyrelight is one: opening a video or song in Explorer while Lyrelight is open, clicking an item of its taskbar list, or
starting it again from the Start menu brings the open window forward (back from the notification area too) and plays what
you opened there; no second Lyrelight opens. Several files opened together in Explorer become one list, in name order.

## In the notification area, and starting with Windows

Both off until you switch them on, in *Settings → General*.

- **Keep Lyrelight running in the notification area:** closing the window with × or `Alt+F4` hides it there, by the clock, and
  whatever plays goes on: songs, the queue, playlists, a video's sound. A click on the icon brings the window back (with the other
  Lyrelight windows that were open); its menu plays, pauses, goes to the next or the one before, and quits. *File → Exit* always
  quits. Opening Lyrelight again, or a file with it, while it waits there brings that window back with it.
- **Start Lyrelight when you sign in to Windows:** in the notification area, minimized, or in its window, as you choose. It's
  listed with Windows' startup apps (*Settings → Apps → Startup*, Task Manager), where it can be switched off as well; uninstalling
  Lyrelight takes it away.

## Startup intro

Opened without a file, Lyrelight begins with its title: the icon comes together, and its playhead becomes a beam of light that opens
into the window. Any key or click skips it. *View → Startup intro* has a longer one that goes through the screen saver's world, and
turns it off.

## Screen saver

When nothing plays, the picture fades to black and the icon comes together with Lyrelight's name. Then a wave of light goes out
over a field of glass pillars, seen from high above, that come up without an end out of an abyss full of fog. Seven strings of
light rise from its middle, lights and cubes, some solid and some of glass, float between the pillars, and the camera winds down
into it. It's a 72-second loop without a seam. The pillars near the middle are the videos you watched lately, taller the longer.
To wake up, the camera goes up again, the lights gather and lead it down into the abyss, and the player fades back in.

- It starts after two minutes without mouse or keyboard when no video is open or the video has ended, also over the media browser,
  and after five minutes of pause. Any key, click or movement ends it and does nothing else; a second one hurries it.
- **Movie mode:** it follows a few seconds after the last film, when the queue has run out. *Up next* and *Are you still
  watching?* come first.
- By itself never while a video plays or opens, over the editor, a dialog or a menu, in the mini player, or once the sleep timer
  has stopped a film.
- **Whenever you like:** `Shift+S`, the button at the right end of the tabs (also in full screen), the one over a film, or the
  context menu. A film waits until you're back, music plays on.
- **On the Stage** everything in front fades and the scene itself fills the screen, moving to the music, with another camera angle
  now and then. There it also starts by itself while music plays, but not over lyrics.
- By itself it starts only if Lyrelight is the window you chose last and no other program's window is above it on that monitor.
  It ends when another program is chosen.
- It fills the whole screen and gives the window back while all is dark. *View → Screen saver → Fill the whole screen* turns
  that off. Volume and media keys don't end it.
- While it's on, neither the screen nor the PC goes to sleep.
- *View → Screen saver* turns the automatic start off and sets the time (30 seconds to 10 minutes). With less movement set in
  Windows or under *Accessibility*, it fades in and the camera stands still.

## Accessibility

*Tools → Accessibility…* or `Ctrl+U`: the accessibility pages of the settings. Everything there works in the whole player, at once, and stays.

- **Seeing:** text and buttons from 100 to 200 % (or as set in Windows), high contrast, less motion, filters for green-, red-
  and blue-weak colour vision and greyscale, dimming of flashing lights.
- **Captions:** font, size, colour, strength, bold, outline, shadow or box with its own colour and strength, height, four
  ready-made styles, or the style set in Windows, all with a preview. They can also apply to subtitles that bring their
  own style.
- **Hearing:** always show captions, prefer captions for deaf and hard of hearing viewers (SDH), softer loud sounds, mono,
  left / right balance.
- **Spoken help:** prefer the described sound track, read subtitles aloud with the voice of Windows (nothing is sent
  anywhere). Screen readers such as Narrator, NVDA and JAWS get the names and states of the controls and the player's messages.
- **Keyboard and time:** every control can be reached with `Tab` and shows where the keyboard is; `F6` jumps between the
  parts of the window. Single-letter shortcuts can be switched off. Skip length, how long controls stay, and how long
  "Up next" and messages wait can be chosen, up to *Wait for me*.

Less motion, high contrast and size follow Windows unless you choose otherwise. Dimming of flashing lights reacts after
the first flashes and can miss some, so it doesn't make a video safe for people with photosensitive epilepsy.

## Automatic captions

*Subtitles → Create captions…* (or the **CC** button) makes captions from a video's sound, using
[whisper.cpp](https://github.com/ggml-org/whisper.cpp) and OpenAI's Whisper speech models on your own processor.

- The first time, it downloads a speech model: **Fast** (60 MB), **Balanced** (190 MB) or **Best** (574 MB). After
  that it works offline. *Tools → Remove speech models…* frees the space.
- It starts at the point you're watching and runs at low priority. Captions show up as they're ready. Measured on an
  i9-12900K: 1 hour of video takes about 2.5 minutes (Fast), 7.5 (Balanced) or 23 (Best); slower PCs take longer.
- Music, noise and silence are skipped. The engine is a separate program that Windows ends together with Lyrelight.
- The language is detected, or choose it. Fast and Balanced can translate to English.
- Finished captions come back each time you open the video. *Save the captions as…* writes an `.srt`, and an option
  saves one next to the video (`name.auto.en.srt`) for other players.
- *Create captions by itself for videos without subtitles* does it whenever you open such a video. It's off at first.

Speech recognition makes mistakes, mostly with names, accents, music and people talking over each other. On short
clips of real people from Google's FLEURS set, this share of the words (characters for Japanese and Chinese) came out
wrong:

| | English | Spanish | German | Portuguese | French | Russian | Japanese | Chinese | Arabic | Korean | Hindi |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Balanced | 11 % | 3 % | 6 % | 8 % | 12 % | 19 % | 8 % | 19 % | 25 % | 30 % | 64 % |
| Fast | 14 % | 9 % | 13 % | 14 % | 23 % | 28 % | 16 % | 26 % | 52 % | 35 % | unusable |

Those are 8 clips per language, many full of names, so take them as a rough guide. About 100 languages can be chosen.

## Keyboard & mouse

Press `F1` in the app for the full list.

| Keys | Action |
|---|---|
| `Alt`, `F10`, `Alt`+letter | The menu (☰), or one of its menus |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Media browser / player / music |
| `Ctrl+F`, `F5`, `Ctrl+wheel` | In the media browser: search, rescan, thumbnail size |
| `Space` / `K` | Play / pause |
| `←` `→` | Previous / next frame |
| `Shift+←/→`, `Ctrl+←/→` | ±1 s, ±5 s |
| `J` / `L` | Shuttle reverse / forward (press again: 2×, 4×, 8×) |
| `[` `]`, `Ctrl+[` `Ctrl+]`, `\` | Speed −/+10 %, −/+1 %, reset to 100 % |
| Wheel / drag / middle-click | Zoom at cursor / pan / fit |
| `0` `1` `2` `4` `8` | Fit, 100 %, 200 %, 400 %, 800 % |
| `P` | Pixel Peep |
| `I` `O`, `Ctrl+L` | Mark In/Out, loop In→Out |
| `PgUp` / `PgDn` | Previous / next video in the list or folder |
| `T`, `Q`, `E`, `W` | Movie mode, queue, enhancements, mini player |
| `0` to `9`, `J` / `L`, `S` | In movie mode: jump to 0 to 90 %, skip back / forward, skip intro or credits |
| `,` / `.` | One frame back / forward |
| `Ctrl+,` | Settings |
| `Ctrl+U` | Accessibility |
| `Shift+E` | Equalizer |
| `Shift+S` | Screen saver |
| `F11` | Full screen / window, on every page |
| `Ctrl+Shift+L` | Open a web link |
| Music: `Space`, `Shift+N` / `P`, `Ctrl+←/→`, `Ctrl+↑/↓` | Play, next / previous song, 5 seconds, volume |
| Music: `T`, `Ctrl+L`, `Q`, `E`, `W`, `F` | Now playing, lyrics, queue, enhancements, mini player, full screen |
| Music: `Ctrl+Shift+T` | Edit tags: one song or thousands; every change can be undone |
| Music: `Ctrl+Shift+A` | Analyzer |
| Music: `Ctrl+Shift+C` | Compare and take notes |
| Music: `Ctrl+Shift+X` | Export as you hear it, check files |
| Music: `Ctrl+Shift+R` | Processors: the enhancements with their real settings, curves, undo |
| Music: `Ctrl+Shift+Y` | Listening diary: a day, week, month or year; the year in review |
| Music: `Ctrl+Shift+M`, `Ctrl+Shift+D` | Monitor section (in it: `D` dim, `M` silent, `R` reference level, `1`–`5` stereo, mono, sides, left, right, `X` exchange, `L` turn the left over); dim |
| `Ctrl+Alt+1` / `2` / `3` | Library, Studio, Stage |
| `Ctrl+Shift+F`, `Ctrl+Shift+W` | Favourite, watch list |
| `Tab`, `F6` | Next control, next part of the window |
| `C`, `G` / `H` | Subtitles on/off, 0.1 s earlier / later (`Shift`: sound) |
| `Ctrl+Shift+U` / `A` | Next subtitle / audio track |
| `F` / double-click | Fullscreen |
| `Ctrl+E`, `Tab` | Editor, Source/Timeline viewer |
| `F12` / `F9` | Append / insert In→Out |
| `B`, `Del`, `Ctrl+D` | Split, ripple delete, duplicate |
| `Ctrl+Z` / `Ctrl+Y` | Undo / redo |
| `Ctrl+M` | Export timeline |

## How it's built

- **Python 3.12 + PySide6 (Qt 6)** for the UI.
- **libmpv** renders into a `QOpenGLWidget` through mpv's render API. Its options are set for exact
  seeking (`hr-seek`), a large back-buffer for fast backward stepping, and no image post-processing.
- Timeline preview is an mpv **EDL** of the clips. Per-clip speed, volume and colour are applied live
  as the playhead crosses clip boundaries.
- **Explorer thumbnails** come from a small C DLL (`IThumbnailProvider`) that runs the bundled FFmpeg in a
  separate process with time and memory limits and no network access, so a damaged file can't affect
  Explorer.
- **FFmpeg** (GPL build: x264, x265, SVT-AV1, ProRes, FFV1) handles probing, thumbnails, waveforms
  and rendering. Each clip is its own seeked input, so long sources render quickly.

```
egplayer/
  app.py           bootstrap
  appicon.py       window icon, follows Windows' light / dark mode
  browser.py       media browser: grid of videos, folder tree, search
  library.py       the video library: locations, scan results, details and thumbnails on demand
  scanner.py       finds video files, as a separate low-priority process
  positions.py     where each video was stopped
  captions.py      automatic captions: speech models, the whisper.cpp job, caption files
  captions_dialog.py "Create captions" dialog
  fullscreen.py    borderless full screen
  movie.py         movie mode: the controls drawn over the film, title screens, seek pictures
  enhance.py       enhancements: settings, sound filters, shaders, looks, black bars
  enhance_panel.py the enhancements panel
  glow.py          ambient glow (OpenGL)
  segments.py      intros and credits, by chapters or audio fingerprints
  comfort.py       dimmed monitors, sleep timer, skip buttons, "still watching?", the kept queue
  mediakeys.py     Windows' media controls and media keys
  tray.py          the icon in the notification area, starting with Windows, Lyrelight being one (another start hands over)
  music/loudness.py Studio's meters; shell/egmeter.h measures in the engine
  music/analyzer.py the analyzer's window; shell/egana.h its spectra in the engine
  music/compare.py versions compared, notes, the blind test; shell/egcmp.h plays them from memory
  music/deliver.py exporting and checking; deliver_window.py its window; shell/egcheck.h finds faults
  music/processors.py the engineer's view of the enhancements: curves, meters, chains
  music/monitor.py the monitor section; shell/egasio.h ASIO in the engine, with two headers of Steinberg's SDK in shell/asio
  music/shuffles.py every song, chosen albums or groups, Surprise me; shuffle_window.py the window to choose them in
  music/stems.py   stems: splitting songs (egstem, a process of its own), the stems kept, how they're mixed
  music/cd.py      audio CDs: the table of contents, reading, secure copying, the CUETools database; cd_window.py its window
  music/convert.py converting and splitting by CUE, checked to the sample; convert_window.py its window
  music/books.py   audiobooks: what's one, places, chapters; book_player.py as they play; books_window.py their window
  music/tapping.py lyrics timed by tapping, by line or by word; tap_window.py its window
  music/alarm.py   the alarm clock and wake timers; alarm_window.py its window and the card while one rings
  music/visuals.py Bars, Wave, Rings and Stereo; milkdrop.py MilkDrop through projectM; visuals_window.py the window
  music/carry.py   copying to a USB drive, a memory card or a folder, checked, with its record; mtp.py phones;
                   carry_window.py its window
  music/servers.py Jellyfin and OpenSubsonic, the keys in Credential Manager, the songs fetched; server_window.py its window
  saver.py         the screen saver and the intro: the scene (OpenGL), the transition, when it starts
  infront.py       whether Lyrelight is the window in front on its monitor
  settings_dialog.py the settings window: every setting, with a search
  corner.py        the buttons for the menu (☰), the screen saver and full screen
  motion.py        how it moves: Windows 11's timings and curves, page fades, pop-ups, smooth scrolling
  music/           the Music tab: engine.py (the sound engine), tags.py, scan.py (a process of its own), db.py (SQLite, filters),
                   player.py (queue and playback), lyrics.py, covers.py, analysis.py, page.py, looks.py, side.py,
                   now.py, stage.py, flow.py (the list of songs), stagefx.py and shots.py (animations, camera), bare.py (the Stage as a screen saver), details.py, enhance.py and fxpanel.py, views.py, ui.py
  equalizer.py     the sound equalizer and its window; eqpresets.py: its presets (written by tools/make_eq_presets.py)
  sources.py       web links and playlist files; what can be played besides files
  discs.py         DVDs and Blu-rays: recognising, refusing protected ones, trying them in a process of their own
  lists.py         favourites and the watch list
  backup.py        settings in a file; backup_dialog.py: which parts to restore
  access.py        accessibility: settings, colour vision, captions, tracks, speech, keyboard and screen readers
  access_dialog.py the Accessibility window
  flash.py         dims flashing lights (OpenGL)
  form.py          the pieces settings pages are made of
  slidepanel.py    panels that slide in over the video
  playqueue.py     the video queue and its panel
  upnext.py        the "Up next" card at the end of a video
  power.py         keeps the screen on while a video plays
  mpvwidget.py     libmpv OpenGL viewer, zoom/pan, pixel inspector, HUD
  transport.py     seek bar + transport controls
  timeline.py      timeline view (trim / move / razor / waveforms)
  panels.py        media pool + inspector
  project.py       clips, magnetic timeline, undo, EDL, projects
  exporter.py      FFmpeg graph builder + render job
  export_dialog.py deliver dialog
  media.py         ffprobe, thumbnails, waveform peaks
  updater.py       update sources (folder / GitHub / URL), download + SHA-256, silent install
  update_dialog.py "Check for updates" dialog
  defaultapp.py    which types open with Lyrelight, link to Windows' Default apps page
  default_dialog.py "Default video player" guide
  version.py       app version + default update source (written by release.ps1)
  mainwindow.py    glue, menus, shortcuts, status-bar update button
shell/
  egthumbs.c       Explorer thumbnail provider DLL (built with Zig by build.ps1)
  egmedia.c        Windows' media controls DLL (built with Zig by setup.ps1 and build.ps1)
  egaudio.c        the sound engine for music (the same), with egfx.h, the processors of the enhancements
  egstem.cpp       the stem separator, egstem.exe (built by tools/build_egstem.ps1), with demucs/: demucs.cpp, made faster
installer/
  Lyrelight.iss     Inno Setup script (per-user install, shortcuts, uninstaller)
  assoc.iss        generated "Open with" / Default-apps registry entries
tools/
  draw_icon.py     the icon's artwork; run it after changing the design (needs Edge or Chrome)
  whisper-licenses.txt  licence notices of the speech engine, shipped with it
  build_egstem.ps1 compiles egstem twice (with AVX2, and for every processor) into bin\stems; setup.ps1 and build.ps1 run it
  stems-licenses.txt    licence notices of the stem separator and the Demucs weights, shipped with them
  copy_fonts.ps1        EG Tessel's six styles and its OFL.txt into assets\fonts from the EG font family folder (not in the
                        source), only if they're under the OFL 1.1; setup.ps1 and build.ps1 run it
  build_projectm.ps1    compiles projectM 4.1.8, GLEW and shell/egprojectm.cpp into bin\projectm\projectM-4.dll (zig c++, no CMake);
                        projectm_gen.py writes the files projectM's CMake would; setup.ps1 and build.ps1 run it
  projectm-licenses.txt licence notices of projectM and GLEW, shipped with them
  milkdrop_presets.py   puts bin\milkdrop together from the pinned preset packs, checked against milkdrop/manifest.tsv, less
                        what milkdrop/removed.txt names; milkdrop/README.md says why (the presets have no licence)
release.ps1        version → exe → installer → latest.json → GitHub Release
```

## Limitations

- The editor has one video track with linked audio. It has no multitrack compositing, titles or transitions
  beyond fades.
- Fades are rendered on export only; the viewer doesn't preview them.
- Reverse playback (`J`) needs the decoder to buffer whole GOPs. Some very long-GOP 4K files can't
  play backwards, and Lyrelight then tells you to step with `←` instead.
- Stream-copy export cuts on keyframes. Use a lossless re-encode preset for frame-exact lossless cuts.

## Licence

Lyrelight is free software under the [GNU General Public License v3.0](LICENSE).

The licences of everything it comes with are in [tools/licenses](tools/licenses) and, in an installed copy, in `licenses`.

It bundles GPL builds of libmpv ([shinchiro/mpv-winbuild-cmake](https://github.com/shinchiro/mpv-winbuild-cmake))
and FFmpeg ([BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds)), and uses Qt for Python
(LGPL) and mutagen (GPL 2 or later) for music tags. ASIO uses two headers of Steinberg's ASIO SDK, under its GPL 3 licence; ASIO is a
trademark of Steinberg Media Technologies GmbH. Automatic captions use whisper.cpp, Silero VAD and OpenAI's Whisper models, all MIT
([notices](tools/whisper-licenses.txt)). Stems use Demucs and its htdemucs weights (Meta, MIT) and demucs.cpp (MIT), with Eigen
(MPL 2.0) ([notices](tools/stems-licenses.txt)). MilkDrop is drawn by projectM 4.1.8 (LGPL 2.1, its source shipped with it) with
GLEW (Modified BSD) ([notices](tools/projectm-licenses.txt)).

**The MilkDrop presets and textures have no licence.** Cream of the Crop and the Milkdrop Texture Pack come as projectM publishes
them; their makers almost never gave a licence, and each preset belongs to whoever made it. projectM shares them as free to use and
takes a preset out when its maker asks, and Lyrelight does the same: every file is listed with its maker in
[tools/milkdrop/manifest.tsv](tools/milkdrop/manifest.tsv), and anything named in
[tools/milkdrop/removed.txt](tools/milkdrop/removed.txt) (a preset, a folder, or everything by someone) is left out of the next
build ([how](tools/milkdrop/README.md)).
