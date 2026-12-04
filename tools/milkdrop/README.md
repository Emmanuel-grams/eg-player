MilkDrop presets and textures in Lyrelight
==========================================

Lyrelight's MilkDrop visuals come with two packs that projectM (the program that draws them) publishes for programs like
this one:

- Cream of the Crop: 9,795 presets, chosen and sorted by Isosceles.
  https://github.com/projectM-visualizer/presets-cream-of-the-crop, commit 0180df21f5e0bd39b9060cc5de420ed2f1f9e509
- Milkdrop Texture Pack: 67 pictures that many presets draw with (the ones MilkDrop came with, and others).
  https://github.com/projectM-visualizer/presets-milkdrop-texture-pack, commit 6368812f27bc747b517218fbf89d21d59afce4d9

Neither has a licence. The presets' makers almost never gave one; each preset belongs to whoever made it. projectM's team
says they have been shared freely for twenty years and are safe to treat as public domain, and that it takes a preset out
when its maker asks. The texture pack says nothing about where its pictures came from beyond that.

Lyrelight ships them knowing this, and keeps a record so any of them can be taken out quickly:

- manifest.tsv lists every file shipped: its pack, path, SHA-256, size, the name its file name gives as its maker (where
  it gives one), and its licence ("none stated" for all of them).
- removed.txt lists what is taken out. The build leaves out everything listed there and says how many it left out.
  A preset's path, a folder, or "by: <name>" for everything with that name in it.

If a maker asks for their presets to be taken out of Lyrelight, add "by: <their name>" to removed.txt, build, and check
the count with:  .venv\Scripts\python.exe -I tools\milkdrop_presets.py . --list

Nothing in Lyrelight's own code depends on any one preset: taking presets out never breaks anything.
