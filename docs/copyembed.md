# /copyembed

Staff publishing tool for A&T Command. Required: title and text. Optional: description and destination text channel (current channel by default).

Example: /copyembed title:Confirm Your Registration text:!confirm description:Copy and paste the command below to confirm your registration.

Text is wrapped in a native Discord fenced code block. Supported clients show a copy control; mobile clients may offer copying through their normal message controls. Enter plain text without triple-backtick fences. Multiline text is preserved. Title: 256 characters; copyable text: 3,500; instructions: 500.

Access: guild owner, existing verification-staff role IDs, optional COPYEMBED_STAFF_ROLE_IDS (comma-separated IDs), or the exact leadership/staff role names in staff_copyembed.STAFF_NAMES. Ordinary driver and mileage rank roles do not grant access. Both the staff member and bot need destination-channel access; the bot also needs Embed Links. Commands are restricted to the configured A&T server. Publishing sends no mention notifications and provides an ephemeral receipt with the posted message link.

Uses the bot's existing application-command sync; no new database, intents, credentials or migrations are required.

Every new /copyembed post uses a single embed containing the instructions, code block and bundled A&T banner. Standard Discord embeds put the image below the text. The bot requires Attach Files in addition to Embed Links. Older posts are unchanged. Asset: assets/branding/copyembed-banner.webp.

Banner generated with the built-in image tool, using the official A&T logo and fleet Scania scene as references. Prompt: polished wide 3:1 Discord company banner, official chrome/electric-blue logo and Union Jack on the left, exact blue fleet Scania on the right, teal aurora, snowy mountains/pines, reflective road, subtle silver wolf and Viking knotwork, fine cyan/chrome trim; no driver names, command text or Discord UI.

The persistent Get Copyable Text button privately returns the exact command as a plain message (up to 1,900 characters), allowing mobile users to long-press and use Copy Text. Longer messages are returned as a UTF-8 text attachment. This does not directly write to a clipboard or execute another bot's command. Native desktop code-block copying remains available. Recreate older two-embed posts with /copyembed to adopt this layout.
