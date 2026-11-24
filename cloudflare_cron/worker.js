/**
 * Cloudflare Worker Cron Trigger (0 INR / No Credit Card).
 * Fires on schedule (11,41 * * * *) and triggers GitHub Actions workflow_dispatch
 * so autonomous publishing never gets dropped by GitHub's shared cron queue.
 * Requires Cloudflare Worker secrets: GH_DISPATCH_PAT, GH_REPO (default ruman2003/vice-desk-cloudflare).
 */
export default {
  async scheduled(event, env, ctx) {
    const repo = env.GH_REPO || "ruman2003/vice-desk-cloudflare";
    const workflow = env.GH_WORKFLOW || "autonomous_247_publisher.yml";
    const token = env.GH_DISPATCH_PAT;

    if (!token) {
      console.error("Missing GH_DISPATCH_PAT secret in Cloudflare Worker.");
      return;
    }

    const url = `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`;
    const resp = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "vice-desk-cloudflare-cron-worker",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({
        ref: "main",
        inputs: { reels_count: "1" },
      }),
    });

    if (!resp.ok) {
      const body = await resp.text();
      throw new Error(`GitHub dispatch failed (${resp.status}): ${body}`);
    }
    console.log(`Dispatched ${repo}/${workflow} at ${new Date(event.scheduledTime).toISOString()}`);
  },
};
