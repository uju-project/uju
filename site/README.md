# Website

The source of the uju website. English pages are in `en/`, Korean pages in `ko/`. The two folders
hold the same pages under the same file names, including `javascripts/language.js`, which keeps the
current page when the language is changed in the header.

The logo and the screenshots are only in `en/images/`. Korean pages and the README of the repository use
the same files: the Korean site is served in `ko/`, so its pages reach them as `../images/`.
`stylesheets/home.css` holds the colours and the layout of the first page, and is the same in both folders.

```console
python site/build.py                                               # both languages, to site/build/
uvx zensical@0.1.6 serve --config-file zensical.toml               # preview while writing (in site/)
```

`build.py` runs `uvx zensical@0.1.6 build` for English (`--clean`, to `build/`) and then for Korean (to
`build/ko/`). English goes first because it owns `build/`. It needs only Python and `uv`.

`build/` is the whole site: static files that any web server can serve, with no program to run.
It can be served under any path (for example `https://example.com/uju/`): the language links in
`extra.alternate` of both configuration files are relative to the site root, with the Korean site in
`ko/`.

## Building a copy with other addresses

The pages show the public repository address in the `git clone` lines and the GitHub link of the first page, and
the configuration files set the public site address (`site_url`, used for canonical links and the
sitemap). To serve a copy where those addresses should be different, pass the new ones:

```console
python site/build.py --repo-url https://git.example.com/uju.git --site-url https://intranet.example.com/uju/
```

The addresses are replaced in the built files (`.html`, `.json`, `.xml`), so the page sources and the
configuration files stay as they are. `--site-url` must end with `/`.
