/**
 * Cloudflare Worker — keep the Render worker awake, every minute.
 *
 * Why: Render free sleeps after 15 minutes with no inbound traffic.
 * This hits /health every minute, so Render never sleeps, and the
 * worker's own scheduler (09:30 entry + 60-second monitor) keeps
 * running. The Worker does NO trading itself — it only pings.
 *
 * Free plan: Cron Triggers run every minute, no credit card.
 * Setup (see SETUP_RENDER_TURSO.md):
 *   1. npx wrangler login
 *   2. npx wrangler secret put RENDER_URL
 *      -> https://delta-algo-worker-xxxx.onrender.com  (no trailing /)
 *   3. npx wrangler secret put WORKER_SECRET   (same value as in Render,
 *      only if you set WORKER_SECRET in Render; otherwise skip this
 *      and the ?secret= part below still works — it is just ignored)
 *   4. npx wrangler deploy
 *
 * The wrangler.toml next to this file already has:
 *   triggers = { cron = ["* * * * *"] }   — every minute, UTC
 *   Do NOT add a second trigger to call /entry at 09:31 IST:
 *   the daily entry is at exactly 09:30 IST only, not after.
 *   A 09:31 entry would be a late entry, which dhruv does not want.
 *   The Render scheduler does the 09:30 entry itself.
 */
export default {
  async scheduled(event, env, ctx) {
    const base = (env.RENDER_URL || "").replace(/\/$/, "");
    if (!base) {
      console.log("RENDER_URL secret is not set — skipping ping");
      return;
    }
    const secret = env.WORKER_SECRET ? `?secret=${env.WORKER_SECRET}` : "";
    try {
      const res = await fetch(`${base}/health${secret}`, { method: "GET" });
      console.log(`keep-alive ${base}/health -> ${res.status}`);
    } catch (e) {
      console.log(`keep-alive failed: ${e.message}`);
    }
  },
  // Visiting the Worker URL in a browser also pings Render — handy for a manual check.
  async fetch(request, env, ctx) {
    return new Response("delta-algo keep-alive worker — cron pings Render /health every minute.\n", {
      headers: { "content-type": "text/plain" },
    });
  },
};
