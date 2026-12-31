# Security architecture

## Processes

| Process | Rights | Reads media | Loads codecs |
| --- | --- | --- | --- |
| Interface | the user's | no | no |
| Decoder worker, `--worker` | low integrity, job object | yes | on demand |
| Player, `--player` | the user's, job object | yes | on demand |
| Thumbnail provider | the user's, in Explorer's isolated host (`dllhost.exe`) | yes | on demand |

A worker lowers its own integrity level before it accepts the first request, so a compromised
decoder cannot write to the user's profile. It can still read files the user can read, and it has
no network filter. That is the main remaining gap. The player keeps normal rights because audio
output and graphics drivers fail at low integrity.

The thumbnail provider decodes inside the host process that Windows starts for it. A crash there costs
one preview and leaves the Explorer alone, but that process runs with the rights of the user.

The job object limits memory, forbids child processes that outlive the program and ends every
worker when the interface exits. A crash in a codec ends one worker; the interface shows an error
for that file and starts a new worker.

## Messages

Requests and replies travel through a small shared mailbox. The reader checks each length against
the message. Pixels arrive in a separate section: the interface asks Windows for the real size of
the mapping and refuses a picture that claims more.

## Limits

- Width, height and buffer sizes are multiplied with checked arithmetic before any allocation.
- The pixel budget is half of the free physical memory, at least 256 MB and at most 8 GB, instead of a
  fixed number of megapixels. A picture beyond it is refused with the numbers in the message, or
  decoded at a lower resolution where the format allows it.
- Files above 4 GB are refused for images. Video and audio are read as streams.
- Animations keep a bounded number of frames; video keeps the frames of its small ring.
- A decode nobody waits for is asked to stop. If it does not react within 120 ms while a new
  picture is wanted, its process is ended.

## Files

- SVG is rendered without scripts, external files or network access. Only `data:` images are used.
- FFmpeg is built without network code, protocols, encoders, muxers, devices and filters. It reads
  through callbacks on the one handle the program opened, so a playlist or reference movie cannot
  open a second file.
- Deleting always goes to the recycle bin and fails rather than deleting permanently.
- Settings and favourites are written to a temporary file first and then moved into place.

## Not covered

- The player and the preview host have no low integrity boundary.
- About 50,000 mutated and truncated files were decoded during development. A continuous fuzzing
  campaign does not exist.
- libktx crashes on Basis ETC1S files with a destroyed codebook. The crash ends one worker.
- Release builds are unsigned.
- Advisories of the bundled libraries have to be tracked by hand; see [DEPENDENCIES.md](DEPENDENCIES.md).
