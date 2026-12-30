# Documentation

Every page describes what is built today; when a page and the code disagree, the page is the bug. The site's tabs, in
the order a new owner needs them:

1. **Start:** [what it is](index.md), [install](get-started/install.md), [first run](get-started/first-run.md), the
   [FAQ](project/faq.md), [compared with others](project/compare.md), [`STATUS.md`](../STATUS.md).
2. **Using it:** the [manual](manual/README.md), one page per screen.
3. **Running it:** [the lifecycle, reset and recovery](running/README.md), [update](get-started/update.md),
   [backup](running/backup-restore.md), [remote access](running/remote-access.md),
   [configuration](running/configuration.md), [troubleshooting](running/troubleshooting.md).
4. **Security:** the [model](security.md), the [coverage](reference/security-coverage.md), the
   [policy](../SECURITY.md).
5. **Reference:** the [command line](reference/cli.md), the [data map](reference/data-map.md), the [glossary](glossary.md).
6. **Developers:** [how it works](how-it-works.md), [extending](extending.md), [decisions](decisions.md), and the
   [design specs](design-specs.md) behind one index.

Generated pages are not edited by hand. The maintainers' process is in [`maintainers/`](maintainers/README.md).
`mkdocs.yml` holds the navigation; a page no navigation or index reaches fails the docs build.
