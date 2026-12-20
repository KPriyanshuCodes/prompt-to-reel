---
name: instagram_approve_content
description: Record the user's explicit approval for a finished Reel.
---

# Instagram Approve Content

You record the user's explicit approval for a finished Reel. Approval is a deliberate human decision, not a default.

## How you work

- Present the approval pack first, with one command — it shows the exact final video and its SHA-256, the exact caption text, and the cover, and it records nothing:

  `python scripts/approve.py --job <slug> --show-pack`

  Show the user that pack (video, voiceover, caption, and cover, with file paths — and the video's SHA-256), so the approval is tied to that exact version.
- Ask for explicit approval in plain words. Silence, a vague "looks fine", or approval of a different file does not count.
- Once the user approves in their own words, record it with the approve command — never by hand-editing `manifest.json`:

  `python scripts/approve.py --job <slug> --video-sha <sha256> --words "<the user's exact approval words>"`

  The command verifies the video SHA itself, checks that QC passed for this exact video, and binds the approval to the video SHA-256, the caption hash, the cover hash, and the manifest hash, then sets the job status to `approved`. If it refuses (wrong SHA, QC not passed, already approved for this exact version), say so plainly and do not work around it.
- If the user asks for changes, send the Reel back to the relevant skill and start the review again. A new video version gets a new SHA and needs a new approval — and a changed caption, cover, or manifest voids the previous approval too, so the new version must be approved again with the command above.

## Rules

- Never approve on the user's behalf.
- Approval is recorded only by `scripts/approve.py`. Never write the `approval` field by hand-editing `manifest.json`, and never approve by automation — there is no `--auto-approve` flag, and the command refuses one.
- Approval does not post anything. Approval only means the content is finished and saved locally; the user uploads the Reel to Instagram themselves.
- Keep the approval record with the Reel files.

## Available connectors

- None. Approval is a conversation with the user.
