# Driver number role handoff

In the configured A&T guild, a human member sending exactly `$getnumber` (case insensitive, surrounding whitespace allowed) is fetched fresh from Discord. Only members holding Want to Join A&T (1565389173727301774) are eligible. The bot adds A&T Transport Driver (1562499224178794546), then removes Want to Join A&T. It does not change account verification, mileage, registration or the external number bot.

This triggers on the command message, not a success receipt from the external number bot. A&T Command must have Manage Roles and its highest role must be above both configured roles. Failed additions never remove the joining role; failed removals can retry on another command. Existing drivers without the joining role are ignored. An independent live-message listener leaves the existing command handler intact and is not invoked by historical mileage scans. No notification messages are posted.
