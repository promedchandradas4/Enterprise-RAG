FROM node:22-slim

WORKDIR /app
COPY . .
ARG RAG_APP_URL=
ARG SITE_URL=
ENV RAG_APP_URL=$RAG_APP_URL
ENV SITE_URL=$SITE_URL
RUN npm run build

ENV PORT=4173
USER node
EXPOSE 4173

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD node -e "fetch('http://127.0.0.1:4173/').then(r => { if (!r.ok) process.exit(1) }).catch(() => process.exit(1))"

CMD ["npm", "run", "preview"]
