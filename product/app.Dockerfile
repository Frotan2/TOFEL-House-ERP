# TOEFL House ERP desktop application image.
#
# Pins (ARG defaults) are copies of docs/engineering/foundation-version-matrix.json,
# guarded by tests/foundation/test_product_packaging.py: the build breaks out of
# contract the moment this file and the matrix disagree. Sources are fetched
# commit-pinned and rev-parse verified exactly like the hosted qualification
# runners; reviewed fixes are applied with source and output digest checks.
ARG PYTHON_VERSION=3.14.7
FROM python:${PYTHON_VERSION}-slim-bookworm AS product-base

ARG NODE_VERSION=24.21.0
ARG YARN_VERSION=1.22.22
ARG BENCH_VERSION=5.31.0
ARG UV_VERSION=0.11.6
ARG FRAPPE_COMMIT=988e54f3c4c291e2077a83809663f123731abe76
ARG ERPNEXT_COMMIT=4048fb70e14d1843956fcdabb7c3cca75a1cbcdd
ARG EDUCATION_COMMIT=93bc7075753369457919720690f80c6d2207b5f2
ARG PAYMENTS_COMMIT=cca07d9f9392e2ea0e521c5975151db9e4b6c321
ARG HRMS_COMMIT=a4768b441cff346def505e27f2a2229ee1e05b9b
ARG FRAPPE_REPOSITORY=https://github.com/frappe/frappe
ARG ERPNEXT_REPOSITORY=https://github.com/frappe/erpnext
ARG EDUCATION_REPOSITORY=https://github.com/frappe/education
ARG PAYMENTS_REPOSITORY=https://github.com/frappe/payments
ARG HRMS_REPOSITORY=https://github.com/frappe/hrms

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
    git curl ca-certificates build-essential pkg-config libffi-dev libssl-dev \
    xz-utils wkhtmltopdf mariadb-client libmariadb-dev file gnupg \
    && rm -rf /var/lib/apt/lists/*
# file: the foundation's bench restore (frappe 16) identifies the backup dump
# with the `file` utility and refuses to run without it; the slim base does
# not ship it, so the runbook's restore procedure would fail on this image.
# libmariadb-dev: mysqlclient (frappe dep) builds from source and finds the
# client library via pkg-config ('Can not find valid pkg-config name').
# The hosted native path proves the same build on ubuntu runners, where the
# dev package is preinstalled; the slim base image needs it added explicitly.
# mysqlclient links against libmariadb.so, which the dev package keeps
# installed for runtime (same image is the runtime).

# Node at the exact pinned version, from the nodejs.org release tarball
# (the same upstream channel the hosted workflow's actions/setup-node uses).
# The tarball's sha256 is verified against the official nodejs.org
# SHASUMS256.txt value: the Product image workflow resolves it live and passes
# it as NODE_TARBALL_SHA256 (and asserts it against the matrix pin), and the
# compose build passes the matrix pin so the owner's local build verifies too.
ARG NODE_TARBALL_SHA256=""
RUN set -eux; \
    curl --fail --silent --show-error --location \
      "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-x64.tar.xz" \
      -o /tmp/node.tar.xz; \
    test -n "${NODE_TARBALL_SHA256}" || { echo "NODE_TARBALL_SHA256 is required; refusing an unverified Node tarball" >&2; exit 1; }; \
    echo "${NODE_TARBALL_SHA256}  /tmp/node.tar.xz" | sha256sum -c -; \
    tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1; \
    rm /tmp/node.tar.xz; \
    node --version; \
    npm install --global "yarn@${YARN_VERSION}"; \
    yarn --version

WORKDIR /build
ENV PATH=/build/tools/bin:$PATH
RUN python -m venv /build/tools \
    && /build/tools/bin/pip install --no-cache-dir \
      "frappe-bench==${BENCH_VERSION}" "uv==${UV_VERSION}"

FROM product-base AS builder

# Commit-pinned upstream source checkouts (same fetch/verify sequence as
# tools/foundation/runtime_install.py and tools/native/run_native.py).
RUN set -eux; \
    for spec in \
      "frappe ${FRAPPE_REPOSITORY} ${FRAPPE_COMMIT}" \
      "erpnext ${ERPNEXT_REPOSITORY} ${ERPNEXT_COMMIT}" \
      "education ${EDUCATION_REPOSITORY} ${EDUCATION_COMMIT}" \
      "payments ${PAYMENTS_REPOSITORY} ${PAYMENTS_COMMIT}" \
      "hrms ${HRMS_REPOSITORY} ${HRMS_COMMIT}"; do \
      set -- $spec; name="$1"; repo="$2"; commit="$3"; \
      git init "/build/sources/${name}"; \
      git -C "/build/sources/${name}" remote add origin "$repo"; \
      git -C "/build/sources/${name}" fetch --depth 1 origin "$commit"; \
      git -C "/build/sources/${name}" checkout --detach FETCH_HEAD; \
      test "$(git -C "/build/sources/${name}" rev-parse HEAD)" = "$commit"; \
    done

# Owned apps from the build context (repository root): copied, then committed
# into throwaway git clones exactly like the placement export, so no app ever
# carries working-tree state and nothing mutates the operator's checkout.
COPY apps/toefl_house /build/owned/toefl_house
COPY apps/foundation_security /build/owned/foundation_security
# Package the canonical Owner decision ledger as immutable release input. The
# enrollment-exit resolver consults this copy and stays fail-closed unless a
# resolved Course Owner record explicitly supersedes D5 for both exit actions.
COPY docs/owner-decisions.json /product/owner-decisions.json
RUN set -eux; \
    for name in toefl_house foundation_security; do \
      find "/build/owned/${name}" -name '__pycache__' -type d -prune -exec rm -rf {} + ; \
      git -C "/build/owned/${name}" init --initial-branch=operator-product; \
      git -C "/build/owned/${name}" add .; \
      git -C "/build/owned/${name}" -c user.name='TOEFL House product build' \
        -c user.email='product@localhost' commit -m 'Exact app export for product image'; \
    done

COPY product/bootstrap.py /product/bootstrap.py
COPY product/activate.py /product/activate.py
COPY product/restore.py /product/restore.py
COPY product/backup.py /product/backup.py
COPY product/native_gpg.py /product/native_gpg.py
COPY product/native_db.py /product/native_db.py
# Host lifecycle data engine (backup/verify/migrate/restore/census/health).
# The Windows installer runs it inside this image so that every operation on
# institutional data uses the release's own bench, site config and MariaDB
# client instead of anything installed on the operator's computer.
COPY product/lifecycle.py /product/lifecycle.py
COPY product/wsgi.py /product/wsgi.py
COPY product/web.cjs /product/web.cjs
COPY product/realtime.cjs /product/realtime.cjs
COPY product/entrypoint.sh /product/entrypoint.sh
COPY tools/foundation/secure_weasyprint.py /product/secure_weasyprint.py
COPY tools/foundation/secure_frappe_python.py /product/secure_frappe_python.py
COPY tools/foundation/python-constraints.txt /product/python-constraints.txt
COPY tools/foundation/secure_hrms.py /product/secure_hrms.py
COPY tools/foundation/hrms-locks /product/hrms-locks
COPY tools/foundation/banking-locks /product/banking-locks
# Reviewed lock overlay for the Socket.IO realtime server (Frappe root; GHSA-3h5v,
# 96hv, 58qx, 2m8v, 677m, gr94, r635). Applied to the disposable Frappe checkout below;
# see docs/engineering/evidence/sec-deps-01/realtime-socketio-2026-10-18/README.md.
COPY tools/foundation/secure_realtime.py /product/secure_realtime.py
COPY tools/foundation/secure_markdown.py /product/secure_markdown.py
COPY tools/foundation/secure_deepmerge.py /product/secure_deepmerge.py
COPY tools/foundation/deepmerge-hashes.json /product/deepmerge-hashes.json
COPY tools/foundation/secure_uri_decoder.py /product/secure_uri_decoder.py
COPY tools/foundation/decoder /product/decoder
COPY tools/foundation/picomatch_build_boundary.py /product/picomatch_build_boundary.py
COPY tools/foundation/fix_setup_sidebar.py /product/fix_setup_sidebar.py
COPY tools/foundation/realtime-locks /product/realtime-locks
# The performance baseline (finding 9) runs inside the deployed image:
# the CI perf step execs it by this exact path. (Every script COPYed
# here must also be allowlisted in .dockerignore - the build context is
# an allowlist - enforced by the packaging guard in
# tests/foundation/test_product_packaging.py.)
COPY product/perf_baseline.py /product/perf_baseline.py
# Signed update engine and its dedicated container entrypoint. The Windows
# updater starts this image with the product folder mounted read-only; the
# engine decides whether an already-downloaded release may be applied.
COPY product/update_engine.py /product/update_engine.py
COPY product/customer_release.py /product/customer_release.py
COPY product/customer-release-trust.json /product/customer-release-trust.json
COPY product/update_host.py /product/update_host.py
COPY product/update_entrypoint.sh /product/update_entrypoint.sh
# Fail the build if a Windows checkout or manually altered build context
# carries CRLFs, a Unicode BOM, or a non-LF kernel shebang into the image.
# The Windows preflight normalizes existing worktrees before docker build;
# this independent in-image check makes bypassing that preflight fail closed.
RUN python3 -c 'from pathlib import Path; import codecs; suffixes={".py",".sh",".js",".json",".css",".md",".txt",".toml",".yaml",".yml",".html",".xml",".csv",".svg",".jinja",".jinja2"}; roots=(Path("/build/owned"),Path("/product")); files=[p for root in roots for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes]; bom=(codecs.BOM_UTF8,codecs.BOM_UTF16_LE,codecs.BOM_UTF16_BE,codecs.BOM_UTF32_LE,codecs.BOM_UTF32_BE); bad=[str(p) for p in files if b"\r" in p.read_bytes() or p.read_bytes().startswith(bom)]; [print("LF/BOM contract violation: "+p) for p in bad]; assert Path("/product/entrypoint.sh").read_bytes().startswith(b"#!/bin/sh\n"), "entrypoint shebang is not LF"; assert Path("/product/activate.py").read_bytes().startswith(b"#!/usr/bin/env python3\n"), "activate shebang is not LF"; assert Path("/product/bootstrap.py").read_bytes().startswith(b"#!/usr/bin/env python3\n"), "bootstrap shebang is not LF"; assert Path("/product/restore.py").read_bytes().startswith(b"#!/usr/bin/env python3\n"), "restore shebang is not LF"; assert Path("/product/backup.py").read_bytes().startswith(b"#!/usr/bin/env python3\n"), "backup shebang is not LF"; assert Path("/product/perf_baseline.py").read_bytes().startswith(b"#!/usr/bin/env python3\n"), "performance shebang is not LF"; raise SystemExit(bool(bad))'
RUN chmod +x /product/entrypoint.sh /product/activate.py /product/update_entrypoint.sh

# Local bench: frappe from the pinned source (not re-resolved), then the rest.
# Yarn Classic keeps upstream lockfiles frozen for nested installs.
#
# The bench CLI hard-refuses to run as root: bench/cli.py change_uid() logs
# "You should not run this command as root" and sys.exit(1) when the
# effective uid is 0 and no frappe_user exists in config.json — this was the
# exact failure of the first ever executed image build (real Windows E2E and
# the hosted diagnostic probe; output: single WARN line, exit 1, before any
# setup step). The hosted-qualification parity is to keep every bench
# operation as a non-root user, exactly like the runner user in the hosted
# installation path — so the frappe user exists before the FIRST bench
# invocation and stays the image's effective user through the one-shot
# bootstrap service and long-lived web entrypoint (both run as frappe).
# Reviewed resolver constraints (tools/foundation/python-constraints.txt) bind
# every bench init/get-app below, whether bench uses uv or pip, exactly as the
# Native lifecycle and Foundation runtime paths do. Builder stage only.
ENV UV_CONSTRAINT=/product/python-constraints.txt \
    PIP_CONSTRAINT=/product/python-constraints.txt
RUN useradd --create-home --home-dir /home/frappe --shell /bin/bash frappe \
    && chown -R frappe:frappe /build
USER frappe
# /build/sources and /build/owned hold git repositories created by root in
# earlier layers; bench clones them locally (git clone <path> --origin
# upstream). Git's safe.directory guard (>=2.35.2, CVE-2022-24765) refuses
# cross-owner .git access as fatal: "detected dubious ownership in
# repository at '<path>'". The chown above keeps every checkout owned by
# the same user that reads it — no git-config exceptions anywhere.
RUN set -eux; printf '%s\n' '--install.frozen-lockfile true' '--install.non-interactive true' > /home/frappe/.yarnrc; \
    bench init /home/frappe/bench \
      --frappe-path /build/sources/frappe \
      --python "$(which python)" \
      --no-backups --skip-redis-config-generation --no-procfile --skip-assets --verbose; \
    yarn cache clean; rm -rf /home/frappe/.cache
RUN set -eux; \
    cd /home/frappe/bench; \
    for name in erpnext education payments hrms; do \
      bench get-app --skip-assets "/build/sources/${name}"; \
    done; \
    bench get-app --skip-assets /build/owned/foundation_security; \
    bench get-app --skip-assets /build/owned/toefl_house; \
    python3 /product/secure_frappe_python.py /home/frappe/bench/apps/frappe; \
    /build/tools/bin/uv pip install --python /home/frappe/bench/env/bin/python --no-deps --upgrade \
      "GitPython==3.2.1" "Pillow==13.0.0" "PyJWT==2.15.1" "pypdf==6.21.4" "oauthlib==4.0.0" \
      "filelock==4.3.3"; \
    /build/tools/bin/uv pip install --python /home/frappe/bench/env/bin/python --no-deps --reinstall --editable /home/frappe/bench/apps/frappe; \
    /home/frappe/bench/env/bin/python /product/secure_frappe_python.py /home/frappe/bench/apps/frappe --verify; \
    uv pip check --python /home/frappe/bench/env/bin/python; \
    mkdir -p /build/sites-seed; \
    cp sites/apps.txt sites/apps.json sites/common_site_config.json /build/sites-seed/; \
    yarn cache clean; rm -rf /home/frappe/.cache
# Fail closed if the pinned Frappe renderer drifts; guard its constructor so
# direct printview/attach_print/Print Format calls cannot bypass the policy.
# The installer verifies the post-patch source digest before the image can boot.
RUN python3 /product/secure_weasyprint.py /home/frappe/bench/apps/frappe \
    && python3 /product/secure_hrms.py /home/frappe/bench/apps/hrms \
    && python3 /product/secure_hrms.py /home/frappe/bench/apps/erpnext --banking
# Frozen overlay, then fail-closed verification of every installed copy of engine.io
# (>= 6.6.13), ws (>= 8.23.0) and socket.io-parser (>= 4.2.7), per realtime-locks
# manifest fixed_minimums. Any drift aborts the build.
RUN python3 /product/secure_realtime.py /home/frappe/bench/apps/frappe
RUN python3 /product/secure_markdown.py /home/frappe/bench/apps/frappe
RUN python3 /product/fix_setup_sidebar.py /home/frappe/bench/apps/frappe
RUN cd /home/frappe/bench/apps/education/frontend && yarn install --frozen-lockfile --non-interactive
RUN python3 /product/secure_deepmerge.py /home/frappe/bench/apps --apps
RUN python3 /product/secure_uri_decoder.py /home/frappe/bench/apps
# Compile all browser bundles on the provider. Customer startup restores this
# seed and verifies the manifest; it never invokes a frontend compiler.
RUN cd /home/frappe/bench && bench build \
    && python3 /product/secure_deepmerge.py /home/frappe/bench/apps --apps --verify --assets --report /build/deepmerge-distribution.json \
    && python3 /product/secure_uri_decoder.py /home/frappe/bench/apps --verify --report /build/uri-decoder-distribution.json \
    && python3 /product/picomatch_build_boundary.py /home/frappe/bench/apps /home/frappe/bench/sites/assets \
    && /home/frappe/bench/env/bin/python -c 'import sys; sys.path.insert(0, "/product"); from bootstrap import export_prebuilt_assets; export_prebuilt_assets()' \
    && yarn cache clean && rm -rf /home/frappe/.cache

# Copy only installed runtime trees. Build checkouts and intermediate chown /
# package-install layers otherwise inflate docker save beyond release limits.
# The common base retains native backup/print tools and the verified Node
# runtime used by Socket.IO. The provider build above excludes Picomatch's
# reviewed build-only copies before copying this bench into the customer image.
FROM product-base AS runtime
RUN useradd --create-home --home-dir /home/frappe --shell /bin/bash frappe
COPY --from=builder --chown=frappe:frappe /home/frappe/bench /home/frappe/bench
COPY --from=builder /product /product
COPY --from=builder /build/sites-seed /build/sites-seed
COPY --from=builder /build/assets-seed /build/assets-seed
COPY --from=builder /build/deepmerge-distribution.json /build/deepmerge-distribution.json
COPY --from=builder /build/uri-decoder-distribution.json /build/uri-decoder-distribution.json
ARG TOEFL_HOUSE_SOURCE_REVISION=unversioned
ARG TOEFL_HOUSE_RELEASE_VERSION=unversioned
RUN printf '%s\n' "$TOEFL_HOUSE_SOURCE_REVISION" > /product/customer-release-revision
# Pillow/WeasyPrint must never reach Ghostscript (GHSA-r543-q48m-4c9j).
# Check the shipped stage AFTER its installs and every cross-stage copy.
RUN if command -v gs >/dev/null 2>&1; then echo "ghostscript present on PATH: GHSA-r543-q48m-4c9j precondition violated" >&2; exit 1; fi
# The compose bind mount (./data/sites) hides the bench's own sites/ files on a
# fresh install; bootstrap.py restores them from /build/sites-seed before the
# first bench call (bench resolves installed apps from sites/apps.txt).
# Package-manager caches (yarn, pip, uv) are removed in the same layer that
# created them: they are first-build-only footprint, never runtime state.

ENV BENCH_DIR=/home/frappe/bench
LABEL org.toefl-house.source-eol="lf-v1" \
      org.toefl-house.source-revision="${TOEFL_HOUSE_SOURCE_REVISION}" \
      org.toefl-house.release-version="${TOEFL_HOUSE_RELEASE_VERSION}"
WORKDIR /home/frappe/bench
USER frappe
EXPOSE 8000 9000
ENTRYPOINT ["/product/entrypoint.sh"]
CMD []
