# Documentation

Every page describes what is built today; when a page and the code disagree, the page is the bug. The site's sections,
in the order a new owner needs them:

1. **Getting started:** [install](get-started/install.md), [first run](get-started/first-run.md),
   [update and uninstall](get-started/update.md).
2. **Using OpenAssist:** the [manual](manual/README.md), one page per screen.
3. **Running it:** [backup and restore](running/backup-restore.md), [remote access](running/remote-access.md),
   [configuration](running/configuration.md), [troubleshooting](running/troubleshooting.md), and
   [operating](operating.md) for reset and recovery.
4. **Concepts:** [how it works](how-it-works.md), [security](security.md), [glossary](glossary.md).
5. **Reference:** the [command line](reference/cli.md), the [contract formats](reference/contracts/README.md), the
   [data map](reference/data-map.md), the [security coverage](reference/security-coverage.md).
6. **Developers:** [extending](extending.md), [decisions](decisions.md), [`specs/`](specs/) (one page per part, close to
   the code), the [seam graph](reference/seam-graph.md).
7. **Project:** [FAQ](project/faq.md), [roadmap](project/roadmap.md), [`STATUS.md`](../STATUS.md) (what is built and how
   well it is proven).

`reference/` pages that a generator or a test holds to the tree are not edited by hand. The maintainers' process and CI
are in [`maintainers/`](maintainers/README.md). `mkdocs.yml` holds the navigation; a page no navigation reaches fails
the docs build.
