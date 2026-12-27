# Production mileage release checklist

The linked mileage worker checks the exact approved commit. The same gate also
protects automatic TrucksBook recovery. All deploys, including calendar-only
updates, must retain that protection and be checked for release authorization.

1. Review the exact release diff, tests, eligibility rules, and data target.
2. Obtain authorization for the exact commit in the existing production service.
   Keep the owner-approval reference, database fingerprint, runtime identities,
   and all existing safety switches unchanged.
3. Set only `AT_V2_REGISTRATION_APPROVED_COMMIT` to the exact reviewed commit
   before the corresponding deployment. Do not use a branch name or wildcard.
4. Verify the deployed SHA and monitor `TRUCKY LINKED ALLOCATION` and
   `AUTO TRUCKSBOOK RECOVERY` for a successful run. A status of disabled now
   includes reason codes (including approved_release_commit_mismatch).
5. Check duplicate/replayed/held results and company totals. Do not manually
   credit held cases without verified evidence and explicit approval.
6. Check an existing credited TrucksBook delivery with retained route metadata
   on the Discord Career card. If the source route is genuinely missing or
   contradictory, it must remain unavailable.
