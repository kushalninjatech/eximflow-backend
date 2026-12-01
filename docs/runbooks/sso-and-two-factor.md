# Single sign-on and two-factor sign-in

Sign-in is Clerk's (ADR 0009, 0037); roles stay ours. ADR 0119 §3–4.

## Two-factor sign-in for a workspace

- Members enrol a second factor (authenticator app, passkey or backup codes) in Clerk's account
  screens (the frontend's `<UserProfile />`). Enable the factors in the Clerk Dashboard →
  User & authentication → Multi-factor.
- An owner or admin turns on **Require two-factor sign-in** (SET-15,
  `PUT /api/v1/workspace/security {"require_two_factor": true}`); their own session must already
  have a second factor (409 `two_factor_enable_first` otherwise).
- From then on every request needs a second factor verified in the session: Clerk's `fva` session
  claim (`[minutes since first factor, minutes since second factor]`, `-1` = none). Without it the
  API answers 403 `two_factor_required`; the frontend sends the person to enrol or re-verify
  (Clerk `useReverification`) and to sign in again.
- Turning it off is the same endpoint with `false`. Every change is audited.

## Single sign-on (SAML or OIDC)

Configuration only, done by EximFlow support in the Clerk Dashboard:

1. The customer verifies their email domain (DNS TXT).
2. Clerk Dashboard → Configure → SSO connections (enterprise connections) → add a SAML or OIDC
   connection for that domain, follow the identity provider's guide (Okta, Entra ID, Google
   Workspace…), and **select the customer's organization** so the connection belongs to it.
3. Keep just-in-time provisioning on: people who sign in through the connection join the
   organization; our webhook (`organizationMembership.created`) gives them the role of their open
   invitation, else viewer (ADR 0077). Owners adjust roles in SET-06.
4. Test with a synthetic user of the customer's domain.

Notes:
- MFA for SSO users is enforced by the customer's identity provider. TODO(verify): how Clerk's
  `fva` reports SSO sign-ins; until verified, leave "Require two-factor sign-in" off for
  SSO-only workspaces (or have members also enrol a Clerk second factor).
- A domain used by an enterprise connection can't also be a Clerk "verified domain" of the same
  organization (Clerk rule).
