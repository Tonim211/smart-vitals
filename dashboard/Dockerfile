# Clinician dashboard — built with Node, served by nginx.
# Build context is the repository root (see docker-compose.yml) so the build can read models/smartvitals_model.json.
FROM node:22-alpine AS build
WORKDIR /repo/dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/index.html dashboard/vite.config.js ./
COPY dashboard/src ./src
COPY models/smartvitals_model.json /repo/models/smartvitals_model.json
ARG VITE_SV_API_URL=http://localhost:8000
ARG VITE_SV_DEMO_AUTH=
ENV VITE_SV_API_URL=$VITE_SV_API_URL VITE_SV_DEMO_AUTH=$VITE_SV_DEMO_AUTH
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /repo/dashboard/dist /usr/share/nginx/html
EXPOSE 80
