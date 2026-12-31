# Tracking conventions

Most mismatches between ad platforms, analytics and the CRM start with inconsistent names. Agree these once and apply them to every link.

| Field | Rule | Example |
|---|---|---|
| `utm_source` | Lowercase, one spelling per platform | `google`, `facebook`, `newsletter` |
| `utm_medium` | One of `cpc`, `paid_social`, `email`, `referral` | `cpc` |
| `utm_campaign` | The platform campaign name, lowercase, words joined by hyphens | `spring-promo-search` |
| CRM `source` | Copied from `utm_source` by the form, never typed by hand | `google` |
| CRM `campaign` | Copied from `utm_campaign` by the form | `spring-promo-search` |

Checks to run monthly: how many leads are "unattributed", how many carry a campaign that matches no ad campaign, and how many aliases were added.
