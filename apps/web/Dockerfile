FROM node:20-slim AS base
WORKDIR /app


FROM base AS deps
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci


FROM base AS build
ENV NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY apps/web ./
RUN npm run build


FROM base AS runner
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=8080

COPY --from=build /app/.next ./.next
COPY --from=build /app/public ./public
COPY --from=build /app/package.json ./package.json
COPY --from=deps /app/node_modules ./node_modules

EXPOSE 8080
CMD ["npm", "run", "start", "--", "-p", "8080"]
