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
**↑ Update to x.y.z**. Click it, then **Download and install**. The installer is SHA-256 verified,
then Lyrelight closes, updates and starts again by itself. *Help → Check for updates…* opens the same
dialog.

Updates come from this repository's
[GitHub Releases](https://github.com/Emmanuel-grams/lyrelight/releases), so every PC with Lyrelight
installed gets them. The **update source** can be changed in that dialog:

| Source | Example |
|---|---|
| A GitHub repository | `Emmanuel-grams/lyrelight` (the default). Uses the latest Release's `Lyrelight-Setup-<ver>.exe` |
| A folder (local or network share) | `D:\Claude Code\EG-Videoplayer\releases`, or any folder `release.ps1` wrote |
| A URL to a manifest | `https://example.com/lyrelight/latest.json` |

Lyrelight isn't code-signed, so security software treats each new version as an unknown program:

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
2. compiles `releases\Lyrelight-Setup-1.2.0.exe` with Inno Setup and writes `releases\latest.json`
   (version, SHA-256, notes), keeping the newest two installers;
3. commits and pushes the code, tags it `v1.2.0`, and publishes a GitHub Release with the installer
   attached. The notes become the release notes shown in the update dialog.

Every installed copy offers the update the next time it starts. Publishing needs the GitHub CLI
signed in (`gh auth login --web`) with push access to the repository. Add `-LocalOnly` to build into
`releases\` without publishing anything.

## Running from source

```powershell
git clone https://github.com/Emmanuel-grams/lyrelight.git
cd lyrelight
powershell -ExecutionPolicy Bypass -File setup.ps1 -InstallerTools  # venv, libmpv, FFmpeg, whisper.cpp, Inno Setup, gh, git
.venv\Scripts\pythonw.exe run.pyw [video file]
powershell -ExecutionPolicy Bypass -File build.ps1                  # just dist\Lyrelight\Lyrelight.exe
```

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

The third tab (`Ctrl+3`). It reads the folders you choose (at first Windows' Music folder), or the whole PC, and never changes a file.

- **Scan this PC** finds every sound on every internal and USB drive: in hidden folders, programs, games and Windows, too, in about 120
  kinds of files (what the tag reader doesn't know, FFmpeg is asked about), and those that are only online, by their names. Only the
  recycle bin and copies of the same files (WinSxS, Avast's sandbox) are left out; *Locations…* can leave out programs, games, hidden folders and
  Windows. Afterwards the whole PC is looked through every 12 hours, and folders with sounds whenever the tab is opened first. *Stop*
  keeps what was found.
- **Sounds:** what such a scan finds that has no album, and is shorter than 30 seconds or belongs to a program or game and names no
  artist, gets a section of its own, so it isn't among the songs, artists and genres. In folders you add yourself, everything is a song.
- **Search** looks only through what's chosen: the folder with what's in it, the album that's open, the playlist, the artist. The box says
  what it is.
- **Enhancements** (`E`): 367 of them in 19 kinds, made out of 44 processors of our own (`shell/egfx.h`): bass, treble, tone, voice, clarity,
  warmth, punch, loudness, stereo, headphones, loudspeakers, 34 rooms, echoes, movement, old machines, repair, pitch, strange ones, and
  surroundings such as rain. Up to 24 at once, in any order, each with its settings; 40 sets to begin with, and your own. *Without* held
  down compares, *Same loudness* keeps the level while comparing. What they cost and how late they make the sound is said.

- **Sound:** a small engine of its own (`shell/egaudio.c`). With nothing switched on, every sample goes to the device's buffer as it
  was in the file, and one song follows another without a sample too many. Output through Windows' mixer, or *exclusive* past
  it, at the song's own rate where the device takes it. The rest is worked out in 64 bits: equalizer, parametric filters (files of AutoEq,
  Equalizer APO or REW, for each output on its own), loudness (ReplayGain, or measured once a song has been played), crossfeed for headphones, balance, mono, speed and pitch, overlapping songs. A peak guard keeps what you change from
  distorting. *Music → Sound*, or the sliders in the bar.
- **Signal path:** the button in the bar says what happens to the sound and shows every step: gold is untouched, blue changed by
  you, grey made smaller.
- **Damaged files:** every song is decoded in a process of its own. One that can't be read is said, and left out.
- **Library:** MP3, FLAC, ALAC, AAC, Opus, Vorbis, WAV, AIFF, APE, WavPack, TTA, Musepack, WMA, DSD and others; several artists, discs,
  compilations, editions, CUE sheets, covers in the file or the folder. Albums, artists, songs, genres, composers, folders.
- **Filters** in the search box: words search everywhere, and `format is lossless and rating at least 3`, `year 1990..1999`,
  `not played` or `added within 30 days` work, with *and*, *or*, *not* and brackets. *Save as playlist* makes one that fills itself.
- **Lyrics** from the tags, or an `.lrc` or `.txt` file beside the song, timed by line or by word. A click on a line goes there.
- Ratings, favourites, playlists (M3U in and out), a queue that's kept, shuffle that keeps an artist's songs apart, a mini player,
  media keys.
- **Three looks** (`Ctrl+Alt+1` to `3`, or the switch at the right of the tabs). The song, the search and the chosen album stay.
  - **Library:** covers in a grid; an album opens in its place. Folders as a tree at the left, as in the media browser. Now playing (`T`)
    has the lyrics over the cover's colours.
  - **Studio:** columns, a table you arrange, the filter as text, levels, spectrum, waveform, signal path, and everything about the
    file that plays: some 50 details, what was measured in its sound, all its tags, and a picture of its frequencies you can click.
  - **Stage:** a map of your albums over the screen saver's world: a panel for each folder or genre, with a picture of what's in it. A click on a folder opens its songs: the chosen one large on a line that stays, the others glide past it (wheel, touchpad, arrows, dragging), folders in it to the right, the way back to the left. A click on an album takes the camera to one
    of 16 angles, the lights take its colour, and its cover flies into the card. Now playing
    takes the whole window: pillars follow the spectrum, strings sound with the notes, fog breathes with the bass, and the angle
    changes with each song and beat. Controls go as in movie mode.
- A video pauses the music; back on the Music tab it goes on. Opening songs from Explorer leads here.

Not in it yet: changing tags, lyrics and album data from the web, similar songs, CDs, podcasts, ASIO. Ratings and playlists aren't part
of the settings backup.

## On top, and settings backup

- *View → Keep on top*: off, while a video plays, or always. Full screen isn't affected; the mini player is always on top.
- *Tools → Back up settings…* writes settings, places, favourites and the queue to a file; *Restore settings…* takes the parts
  you choose from one. A file can't change where updates come from or where things are saved, and can't add folders on other
  computers.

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

- It starts after a minute without mouse or keyboard when no video is open or the video has ended, also over the media browser,
  and after five minutes of pause. Any key, click or movement ends it and does nothing else; a second one hurries it.
- **Movie mode:** it follows a few seconds after the last film, when the queue has run out. *Up next* and *Are you still
  watching?* come first.
- By itself never while a video plays or opens, over the editor, a dialog or a menu, in the mini player, or once the sleep timer
  has stopped a film.
- **Whenever you like:** `Shift+S`, the button at the right end of the tabs (also in full screen), the one over a film, or the
  context menu. A film waits until you're back, music plays on.
- **On the Stage** everything in front fades and the scene itself fills the screen, moving to the music, with another camera angle
  now and then. There it also starts by itself while music plays, but not over lyrics.
- It fills the whole screen and gives the window back while all is dark. By itself it does so only if Lyrelight is the window in
  front. *View → Screen saver → Fill the whole screen* turns that off. Volume and media keys don't end it.
- While it's on, neither the screen nor the PC goes to sleep.
- *View → Screen saver* turns the automatic start off and sets the time (30 seconds to 10 minutes). With less movement set in
  Windows or under *Accessibility*, it fades in and the camera stands still.

## Accessibility

*Tools → Accessibility…* or `Ctrl+U`. Everything there works in the whole player, at once, and stays.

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
| `Ctrl+U` | Accessibility |
| `Shift+E` | Equalizer |
| `Shift+S` | Screen saver |
| `F11` | Full screen / window, on every page |
| `Ctrl+Shift+L` | Open a web link |
| Music: `Space`, `Shift+N` / `P`, `Ctrl+←/→`, `Ctrl+↑/↓` | Play, next / previous song, 5 seconds, volume |
| Music: `T`, `Ctrl+L`, `Q`, `E`, `W`, `F` | Now playing, lyrics, queue, enhancements, mini player, full screen |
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
  saver.py         the screen saver and the intro: the scene (OpenGL), the transition, when it starts
  corner.py        the buttons for the screen saver and full screen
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
installer/
  Lyrelight.iss     Inno Setup script (per-user install, shortcuts, uninstaller)
  assoc.iss        generated "Open with" / Default-apps registry entries
tools/
  draw_icon.py     the icon's artwork; run it after changing the design (needs Edge or Chrome)
  whisper-licenses.txt  licence notices of the speech engine, shipped with it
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
(LGPL) and mutagen (GPL 2 or later) for music tags. Automatic captions use whisper.cpp, Silero VAD and OpenAI's Whisper models, all MIT
([notices](tools/whisper-licenses.txt)).
