# Build context is assembled by scripts/build-open5gs-v2.1.sh from an explicit
# allowlist. Subscriber database and runtime credential files are not copied.
FROM ubuntu@sha256:076e7bf82319619f28dd0aa9c02ab34b055ad37100395b4f49a2ffba04fb5e11
ENV SOURCE_DATE_EPOCH=1793923200
ENV DEBIAN_FRONTEND=noninteractive PORTABLE_IMAGE_BUILD=1
COPY build-support/bootstrap-ca.pem /etc/ssl/certs/ca-certificates.crt
COPY build-support/apt-snapshot.sh /recipe/build-support/apt-snapshot.sh
COPY locks/apt-core.txt /recipe/locks/apt-core.txt
RUN sh /recipe/build-support/apt-snapshot.sh jammy \
 && apt-get update \
 && xargs -r apt-get install -y --no-install-recommends < /recipe/locks/apt-core.txt \
 && dpkg-query -W > /recipe/installed-packages.txt \
 && rm -rf /var/lib/apt/lists/*
COPY locks /recipe/locks
COPY build-support /recipe/build-support

ARG BUILD_JOBS=2
COPY vendor/*.tar.gz /recipe/vendor/
COPY vendor/node-v20.19.5-linux-x64.tar.xz vendor/mongodb-org-server_6.0.27_amd64.deb /recipe/vendor/
COPY vendor/npm /recipe/vendor/npm
COPY vendor/core-wheels /recipe/vendor/core-wheels
# Verify package/runtime artifacts before extracting or installing.
RUN python3 -c 'import sys; sys.path.insert(0,"/recipe/build-support"); from verify_inputs import verify; verify(groups=["core"])' \
 && python3 /recipe/build-support/prepare_sources.py open5gs /open5gs \
 && tar -xJf /recipe/vendor/node-v20.19.5-linux-x64.tar.xz --strip-components=1 -C /usr/local \
 && printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d && chmod +x /usr/sbin/policy-rc.d \
 && apt-get update \
 && apt-get install -y --no-install-recommends /recipe/vendor/mongodb-org-server_6.0.27_amd64.deb \
 && dpkg-query -W > /recipe/installed-packages.txt \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /open5gs
RUN --network=none meson setup build --prefix=/open5gs/install --wrap-mode=nodownload \
 && ninja -j ${BUILD_JOBS} -C build \
 && ninja -C build install
RUN --network=none cd /open5gs/webui \
 && npm ci --offline --omit=optional --no-audit --no-fund
RUN --network=none python3 -m pip install --no-index --find-links=/recipe/vendor/core-wheels \
      --require-hashes -r /recipe/locks/core-python.lock \
 && python3 -m pip check
COPY open5gs/open5gs-5gc.yml.in /open5gs/open5gs-5gc.yml.in
COPY open5gs/open5gs_entrypoint.sh open5gs/add_users.py open5gs/setup_tun.py /open5gs/
ENV PATH="${PATH}:/open5gs/build/tests/app/"
ENTRYPOINT ["./open5gs_entrypoint.sh"]
