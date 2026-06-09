# Information Security Policy (v5.0)
Effective 2026-02-15. Mandatory for all staff.

## Access control
Access follows least-privilege. Production system access requires manager approval and is reviewed quarterly. Multi-factor authentication (MFA) is mandatory for all corporate and cloud accounts.

## Data classification
Four tiers: Public, Internal, Confidential, Restricted. Restricted data (PII, financial records, secrets) must be encrypted at rest and in transit and may never be copied to personal devices.

## Passwords and secrets
Minimum 14 characters. Secrets (API keys, tokens) must be stored in the approved secrets manager, never in code or chat. Rotate credentials every 90 days or immediately on suspected exposure.

## Incident reporting
Report suspected incidents to the Security team within 1 hour of discovery. Do not attempt to investigate compromised systems theself.
