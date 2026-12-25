FROM node:24-bookworm-slim
WORKDIR /app
COPY package*.json ./
RUN chmod 0644 package*.json && npm ci --omit=dev --no-audit --no-fund
COPY src ./src
# A git update under umask 077 can leave source readable only by root.
# Normalize the image copy only. Compose runs it with a separate numeric UID.
RUN chmod -R a+rX src
USER node
CMD ["node","src/server.js"]
