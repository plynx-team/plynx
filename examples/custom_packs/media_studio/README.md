# Media Studio

Video review and frame extraction use `ffmpeg` and `ffprobe`. Use both commands from one prebuilt FFmpeg release that supports your operating system and architecture. Keep Python dependencies in `uv.lock`.

The verified pair came from the `ffmpeg` package on Debian 12 arm64. Its metadata lists the Debian Multimedia Maintainers and version `8:5.1.9-0+deb12u1+rpt1`. Record the publisher, platform and package version or release checksum for the pair you use.

From the workspace root, expose an existing pair in `.plynx/tools/media_studio/bin/`. For the verified Debian package, use these links and check that the versions match.

```sh
mkdir -p .plynx/tools/media_studio/bin
ln -s /usr/bin/ffmpeg .plynx/tools/media_studio/bin/ffmpeg
ln -s /usr/bin/ffprobe .plynx/tools/media_studio/bin/ffprobe
.plynx/tools/media_studio/bin/ffmpeg -version
.plynx/tools/media_studio/bin/ffprobe -version
```

On other platforms, expose the corresponding binaries, links or launchers in the same directory. CLI runs, browser runs and `plynx run-node` fall back to the inherited `PATH` for missing commands. After changing the pair, start a fresh `plynx run --no-cache` to bypass lookup.
