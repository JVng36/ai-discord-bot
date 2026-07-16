# voices/ — reference audio for voice cloning

Drop reference clips here and point persona frontmatter at them:

```yaml
voice: chatterbox
voice_ref: voices/mychar.wav
```

**A good reference clip:** 10–20 seconds, one speaker, quiet room, no music,
natural expressive speech. Content doesn't matter — delivery does.

**Recording on Windows:** the built-in Sound Recorder app saves `.m4a`;
convert to wav from the project root with:

```powershell
ffmpeg -i "C:\path\to\Recording.m4a" voices\mychar.wav
```

Only clone voices you have rights to: your own, a consenting person's, or a
performance you created. This folder is gitignored — clips of real voices
are personal data and stay on this machine.
