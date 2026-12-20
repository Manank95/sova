# The screenshot image (`make dashboard-shots-image`, built once): Playwright's own image with
# the `playwright` npm package installed in /work, where scripts/shots.mjs is mounted. Every
# later `make dashboard-shots-offline` runs without reaching a package registry. Bump both
# versions together (the package must match the browsers the image carries).
FROM mcr.microsoft.com/playwright:v1.49.1-noble
WORKDIR /work
RUN npm init -y >/dev/null && npm i --no-audit --no-fund playwright@1.49.1 >/dev/null
