# Enterprise RAG · Landing page

A static, dependency-free marketing site for the Enterprise RAG project. Everything lives in this
`landing/` folder; nothing outside it is used or changed.

```
landing/
├── src/                     # the site (edit these)
│   ├── index.html           # home page
│   ├── privacy.html  terms.html
│   ├── assets/css/styles.css
│   ├── assets/js/main.js    # menu, role demo, copy button, scroll reveal
│   ├── assets/fonts/        # Inter + Plus Jakarta Sans (self-hosted, OFL licensed)
│   ├── assets/img/og.jpg    # 1200×630 social preview
│   └── favicon.*, icon-*.png, apple-touch-icon.png, site.webmanifest
├── build.mjs                # copies src/ → dist/, fills in the site URL, verifies the output
├── serve.mjs                # local preview with Netlify's headers, pretty URLs and fallback
├── netlify.toml             # build, redirects, security and cache headers
└── package.json
```

## Run locally

Requires Node 22 or newer. There is nothing to install.

```bash
cd landing
npm run build      # → dist/
npm run preview    # → http://localhost:4173
npm test           # offline server security and routing checks
```

The preview server sends the same headers as Netlify, including the Content-Security-Policy,
so anything the policy would block shows up in the browser console before you deploy.

Start the assistant from the project root with `uv run app.py`, then open
`http://localhost:4173/landing`. Its buttons and embedded chat point to
`http://localhost:7860`. Docker Compose builds the page for `http://localhost:7861`.
Configure local credentials in `.env`, or use `DEV_MODE=true` for local testing.

The AWS connection is currently commented out in `build.mjs`:

```js
// appUrl = "https://ra-enterprise.duckdns.org";
```

When the AWS server is ready and HTTPS and login work, uncomment that line, run
`npm run build`, and deploy the resulting `dist/` folder using the deployment steps below.
Comment it again and rebuild to return to local testing. The generated HTML gets the URL,
so the buttons and embedded chat also work without browser JavaScript.

## Deploy to Netlify

1. Push the repository to GitHub, GitLab or Bitbucket and choose **Add new site → Import an existing project** in Netlify.
2. Set **Base directory** to `landing`. Netlify reads `landing/netlify.toml` for everything else
   (build command `npm run build`, publish directory `dist`, Node 22).
3. Deploy. Add your custom domain under **Domain management**; Netlify issues the HTTPS
   certificate and redirects `http://` to `https://` automatically.

With the Netlify CLI instead: `cd landing && npx netlify-cli deploy --build --prod`.

### What the build checks

`npm run build` fails, and Netlify does not publish, if any of these are true:

- a plain `http://` URL anywhere in the output (mixed content)
- an internal link, asset, CSS `url()` or `#anchor` that does not exist
- a page missing its title, description, canonical, Open Graph or Twitter tags, favicon, or single `<h1>`
- inline scripts, inline styles or `on…=` handlers, which the CSP blocks

Canonical, Open Graph and sitemap URLs use Netlify's `URL` variable (your primary domain).
Set `SITE_URL=https://your-domain` in Netlify's environment variables to override it.
While the AWS line is commented out, `RAG_APP_URL` only accepts local HTTP URLs on
`localhost` or `127.0.0.1`, on port 7860 or 7861. Existing remote environment values
cannot silently reconnect the page to AWS. The uncommented AWS line takes priority.

### Security headers

Every Netlify response gets HSTS (2 years), `X-Frame-Options: SAMEORIGIN`,
`X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`,
a `Permissions-Policy`, `Cross-Origin-Opener-Policy` and a strict Content-Security-Policy.
Scripts, styles, fonts and images are self-hosted. The CSP also permits the configured
HTTPS assistant frame and the local development assistant on ports 7860 and 7861. The local
HTTP preview omits HSTS and `upgrade-insecure-requests`.
HSTS deliberately leaves out `includeSubDomains` and `preload`: add them in `netlify.toml` only once
every subdomain of your custom domain serves HTTPS (see hstspreload.org; preload is hard to undo).

### The `/* → /index.html` fallback

Any URL without a matching file serves the home page with status 200, so links into the page never
break. The trade-off is that mistyped URLs are not 404s for search engines (canonical tags point them
at the home page). To serve real 404s instead, delete the `[[redirects]]` block in `netlify.toml`.

## Editing

- Copy and sections: `src/index.html`. Colours, spacing and type: the tokens at the top of `src/assets/css/styles.css`.
- **Use-case cards** (“Who it’s for”) describe how teams use the product. When you have real
  customer quotes with permission, put them in the same `.quote` cards with the person’s
  name and role.
- The social image is `src/assets/img/og.jpg` (1200×630). Replace it with the same size and name.
- The legal pages are a plain-language starting point. Have them reviewed for your jurisdiction
  before launch.
