# Vice Desk 24/7 Cloudflare Edition
> **100% Zero-Cost Autonomous GTA 6 Reel Pipeline powered by Cloudflare Workers AI, Universal Free Storage (Supabase / Cloudinary / R2), and GitHub Actions.**

[![24/7 Autonomous Publisher](https://github.com/ruman2003/vice-desk-cloudflare/actions/workflows/autonomous_247_publisher.yml/badge.svg)](https://github.com/ruman2003/vice-desk-cloudflare/actions/workflows/autonomous_247_publisher.yml)

---

## 🌟 Zero-Cost Architecture Overview

This project is a refactored, production-ready adaptation of the **Nov 21 Railway GTA 6 Intelligence Pipeline**, completely restructured to eliminate recurring hosting costs and credit card barriers:

```
┌────────────────────────────────────────────────────────────────────────┐
│                   GitHub Actions (24/7 Cron Engine)                    │
│   • Runs scheduled runs (every 30 mins / hourly)                       │
│   • Ingests 70s-75s 1080p stream footage via yt-dlp (Cookie-less)      │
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
│       Universal Free Storage (Supabase Storage / Cloudinary / R2)      │
│   • 100% Free with NO Credit Card Required (GitHub Login on Supabase)  │
│   • Direct public MP4 CDN link with HTTP 206 Range streaming support   │
│   • Auto-prunes older media (keeps storage footprint < 100 MB)         │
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

In your GitHub repository:
👉 **`Settings` ➔ `Secrets and variables` ➔ `Actions` ➔ `New repository secret`**:

### 1. Cloudflare Workers AI (Free 10,000 Neurons / Day)
* `CLOUDFLARE_ACCOUNT_ID`: Found in Cloudflare Dashboard ➔ Workers & Pages ➔ Overview (Right Sidebar).
* `CLOUDFLARE_API_TOKEN`: Cloudflare Dashboard ➔ My Profile ➔ API Tokens ➔ Create Custom Token (`Workers AI: Read+Edit`, `Account: Read`).

### 2. Video Storage (Choose Option A or Option B — NO CARD REQUIRED!)

#### Option A: Supabase Storage (Recommended #1 — Best for India, 0 Card)
1. Sign up / login at [Supabase](https://supabase.com) using your GitHub account (No credit card needed).
2. Create a free project (e.g. `vice-reels`).
3. In left sidebar: Click **Storage** ➔ **New Bucket** ➔ Name it `reels` ➔ Toggle **Public bucket: ON**.
4. In **Project Settings** (gear icon) ➔ **API**:
   * Add secret: `SUPABASE_URL` = `Project URL` (e.g. `https://xyzproject.supabase.co`)
   * Add secret: `SUPABASE_KEY` = `anon` public key (or `service_role` secret key).

#### Option B: Cloudinary (Alternative — 0 Card)
1. Sign up at [Cloudinary](https://cloudinary.com) for free (25 GB free monthly allowance, No credit card needed).
2. Copy your **API Environment variable** from dashboard (`CLOUDINARY_URL=cloudinary://...`)
   * Add secret: `CLOUDINARY_URL`

### 3. Instagram Reels Publishing
* `INSTAGRAM_ACCESS_TOKEN`: Your Meta Graph API access token with `instagram_content_publish`.
* `INSTAGRAM_ACCOUNT_ID`: `17841467596649798` (for `@hritiksingh_8`).

---

## 🚀 How to Run

### 1. Fully Autonomous in Cloud (GitHub Actions)
Once secrets are added, go to **Actions** tab on GitHub:
1. Select **24/7 Autonomous GTA 6 Reel Publisher**.
2. Click **Run workflow**.
3. It will run automatically on schedule every 30-60 minutes 24/7!

### 2. Run Locally on your PC
```bash
python scripts/run_autonomous_cycle.py --audit-only
python scripts/run_autonomous_cycle.py --count 1
```
