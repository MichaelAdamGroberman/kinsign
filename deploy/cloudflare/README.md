# Kinsign on Cloudflare

Runs the repo's Docker image as a single Cloudflare container with a Worker in front.

- Needs the Workers Paid plan. Containers are not part of the free plan.
- Needs Docker on the machine that deploys, because Wrangler builds the image.
- The Gemini key is a Worker secret, never a file: `npx wrangler secret put GEMINI_API_KEY`.
- The container sleeps after 30 minutes without visitors. Waking takes a few seconds, and the
  visitor counts start again from zero, because the container's disk does not outlive a sleep.

    cd deploy/cloudflare
    npm install
    npx wrangler secret put GEMINI_API_KEY
    npx wrangler deploy

This setup has not been deployed yet.
