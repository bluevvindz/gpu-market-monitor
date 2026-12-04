# Moving the site to a custom domain

The site already works at a root domain. `site.yml` reads the base path from
`actions/configure-pages`, which returns `/gpu-market-monitor` today and an empty
base once a custom domain is set, and `astro.config.mjs` uses it. No code change
is needed for the switch, and the github.io address keeps working until then.

Recommended: serve the site on a subdomain such as `gpu.<yourdomain>`, and keep
the root of the domain for a portfolio page later. The steps below use
`gpu.example.com`; swap in the real name.

## 1. Buy the domain

Any registrar works (Cloudflare Registrar and Porkbun sell at cost). Turn on the
registrar's free WHOIS privacy.

## 2. Verify the domain with GitHub (stops anyone else claiming it)

1. GitHub > your avatar > **Settings** > **Pages** (the account page, not the repo's).
2. **Add a domain**, enter `example.com` (the bare domain).
3. GitHub shows a TXT record. At the registrar's DNS page, add it exactly:
   - Type `TXT`, name `_github-pages-challenge-bluevvindz`, value as shown.
4. Wait a few minutes, then click **Verify**.

## 3. Point the subdomain at GitHub

At the registrar's DNS page add one record:

| Type  | Name  | Value                 |
|-------|-------|-----------------------|
| CNAME | `gpu` | `bluevvindz.github.io` |

If you use Cloudflare DNS, set the record to **DNS only** (grey cloud), or GitHub
cannot issue the HTTPS certificate.

If you want the site at the bare domain instead (`example.com`), add these
instead of the CNAME:

| Type | Name | Value |
|------|------|-------|
| A    | `@`  | `185.199.108.153` |
| A    | `@`  | `185.199.109.153` |
| A    | `@`  | `185.199.110.153` |
| A    | `@`  | `185.199.111.153` |
| AAAA | `@`  | `2606:50c0:8000::153` |
| AAAA | `@`  | `2606:50c0:8001::153` |
| AAAA | `@`  | `2606:50c0:8002::153` |
| AAAA | `@`  | `2606:50c0:8003::153` |
| CNAME | `www` | `bluevvindz.github.io` |

## 4. Tell the repo about it

1. Repo **Settings** > **Pages** > **Custom domain**: enter `gpu.example.com`, **Save**.
   (With Actions deployments no `CNAME` file is needed in the repo.)
2. Wait for the DNS check to go green, then tick **Enforce HTTPS** (the
   certificate can take up to an hour; the box is greyed out until then).

## 5. Rebuild the site (required)

The live build still has `/gpu-market-monitor` baked into its links, so the
new domain shows unstyled pages until the next build. Run it now:
**Actions** > **site** > **Run workflow** on `main` (or ask a Claude thread to
dispatch it). The build picks up the empty base path automatically.

## 6. Check

- `https://gpu.example.com/` loads with styles and charts, and the nav links work.
- `https://bluevvindz.github.io/gpu-market-monitor/` redirects to the new domain
  (GitHub does this on its own once a custom domain is set).
- View source on any page: `<link rel="canonical">` shows the new domain.

## Rolling back

Clear the custom domain in repo Settings > Pages and re-run the `site` workflow.
