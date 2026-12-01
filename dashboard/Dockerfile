# Clinician dashboard — static build served by nginx
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.js ./
COPY src ./src
ARG VITE_SV_API_URL=http://localhost:8000
ARG VITE_SV_DEMO_AUTH=
ENV VITE_SV_API_URL=$VITE_SV_API_URL VITE_SV_DEMO_AUTH=$VITE_SV_DEMO_AUTH
RUN npm run build

FROM nginx:1.27-alpine
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 80
