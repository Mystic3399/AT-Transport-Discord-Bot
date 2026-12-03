# /copyembed

Staff publishing tool for A&T Command. Required: title and text. Optional: description and destination text channel (current channel by default).

Example: /copyembed title:Confirm Your Registration text:!confirm description:Copy and paste the command below to confirm your registration.

Text is wrapped in a native Discord fenced code block. Supported clients show a copy control; mobile clients may offer copying through their normal message controls. Enter plain text without triple-backtick fences. Multiline text is preserved. Title: 256 characters; copyable text: 3,500; instructions: 500.

Access: guild owner, existing verification-staff role IDs, optional COPYEMBED_STAFF_ROLE_IDS (comma-separated IDs), or the exact leadership/staff role names in staff_copyembed.STAFF_NAMES. Ordinary driver and mileage rank roles do not grant access. Both the staff member and bot need destination-channel access; the bot also needs Embed Links. Commands are restricted to the configured A&T server. Publishing sends no mention notifications and provides an ephemeral receipt with the posted message link.

Uses the bot's existing application-command sync; no new database, intents, credentials or migrations are required.

Every new /copyembed post includes the bundled A&T aurora banner above the native text embed. The bot requires Attach Files in addition to Embed Links. Older posts are unchanged. Asset: assets/branding/copyembed-banner.webp.

Banner generated with the built-in image tool, using the official A&T logo and fleet Scania scene as references. Prompt: polished wide 3:1 Discord company banner, official chrome/electric-blue logo and Union Jack on the left, exact blue fleet Scania on the right, teal aurora, snowy mountains/pines, reflective road, subtle silver wolf and Viking knotwork, fine cyan/chrome trim; no driver names, command text or Discord UI.
