# Vice Desk 24/7 Cloudflare Edition
> **100% Zero-Cost Autonomous GTA 6 Reel Pipeline powered by Cloudflare Workers AI, Cloudflare R2, and GitHub Actions.**

[![24/7 Autonomous Publisher](https://github.com/ruman2003/vice-desk-cloudflare/actions/workflows/autonomous_247_publisher.yml/badge.svg)](https://github.com/ruman2003/vice-desk-cloudflare/actions/workflows/autonomous_247_publisher.yml)

---

## 🌟 Zero-Cost Architecture Overview

This project is a refactored, production-ready adaptation of the **Nov 21 Railway GTA 6 Intelligence Pipeline**, completely restructured to eliminate recurring hosting costs:

```
┌────────────────────────────────────────────────────────────────────────┐
│                   GitHub Actions (24/7 Cron Engine)                    │
│   • Runs scheduled runs (every 30 mins / hourly)                       │
│   • Ingests 70s-75s 1080p stream footage via yt-dlp                   │
│   • Slices audio & renders 1080x1920 60FPS vertical video via FFmpeg   │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│             Cloudflare Workers AI (10,000 Free Neurons / Day)          │
│   • Audio Transcription: @cf/openai/whisper (~50 Neurons/reel)         │
│   • Viral Hooks & Copywriting: @cf/meta/llama-3.1-8b (~50 Neurons/reel)│
│   • Total AI Cost: $0.00 (Supports up to ~100 reels daily for free!)   │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│             Cloudflare R2 Object Storage (10 GB Free + Zero Egress)    │
│   • Stores rendered MP4 reels with public r2.dev / custom domain       │
│   • Zero Egress Fees: Meta Instagram fetches video with $0 bandwidth   │
│   • Auto-prunes older media (keeps storage strictly < 1 GB)            │
└──────────────────────────────────┬─────────────────────────────────────┘
                                   │
                                   ▼
┌────────────────────────────────────────────────────────────────────────┐
│             Instagram Reels (Meta Graph API v19.0)                     │
│   • Direct automated publishing to @hritiksingh_8                      │
│   • Anti-duplicate ledger guarantees each moment is posted only once   │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 🔑 Required GitHub Secrets

To run this autonomously 24/7 on GitHub Actions with $0 cost, add the following secrets in your GitHub repository:
👉 **Repository `Settings` ➔ `Secrets and variables` ➔ `Actions` ➔ `New repository secret`**:

| Secret Name | Where to Get It | Purpose |
| :--- | :--- | :--- |
| `CLOUDFLARE_ACCOUNT_ID` | Cloudflare Dashboard ➔ Workers & Pages ➔ Overview (Right Sidebar) | Identifies your Cloudflare account |
| `CLOUDFLARE_API_TOKEN` | Cloudflare Dashboard ➔ My Profile ➔ API Tokens ➔ Create Custom Token (`Workers AI: Read+Edit`, `Account: Read`) | Authenticates Workers AI calls |
| `R2_ACCESS_KEY_ID` | Cloudflare Dashboard ➔ R2 ➔ Manage R2 API Tokens ➔ Create API Token | Authenticates R2 S3 client |
| `R2_SECRET_ACCESS_KEY` | Cloudflare Dashboard ➔ R2 ➔ Manage R2 API Tokens | Authenticates R2 S3 client |
| `R2_BUCKET_NAME` | Cloudflare Dashboard ➔ R2 ➔ Create Bucket (e.g. `vice-reels-public`) | Name of bucket storing reels |
| `R2_PUBLIC_DOMAIN` | R2 Bucket Settings ➔ Public Access (enable `r2.dev` or custom domain) | Public URL where Instagram downloads video |
| `INSTAGRAM_ACCESS_TOKEN` | Meta Graph API Explorer / Meta Business Suite | Access token with `instagram_content_publish` |
| `INSTAGRAM_ACCOUNT_ID` | `17841467596649798` (for `@hritiksingh_8`) | Instagram Business/Creator Account ID |
| `YOUTUBE_COOKIES_BASE64` | (Optional) Base64 string of `youtube_cookies.txt` | Bypasses YouTube bot checks on cloud runners |

---

## 🚀 How to Run

### 1. Fully Autonomous in Cloud (GitHub Actions)
Once the secrets are set, the workflow `.github/workflows/autonomous_247_publisher.yml` will trigger automatically on schedule. You can also trigger it manually anytime:
1. Go to **Actions** tab on GitHub.
2. Select **24/7 Autonomous GTA 6 Reel Publisher**.
3. Click **Run workflow**.

### 2. Run Locally on your PC
```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Configure .env (copy from .env.example)
cp .env.example .env

# 3. Run System Audit
python scripts/run_autonomous_cycle.py --audit-only

# 4. Run a single publish cycle
python scripts/run_autonomous_cycle.py --count 1

# 5. Run continuous 24/7 daemon
python scripts/run_autonomous_cycle.py --daemon --interval 900
```

---

## 🧪 Verification & Tests
Run all unit and integration tests locally:
```bash
pytest tests/test_cloudflare_zero_cost.py -v
```
