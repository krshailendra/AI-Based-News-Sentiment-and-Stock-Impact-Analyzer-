# Build the static dashboard, serve it with nginx.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG VITE_API_URL=http://localhost:8000
ARG VITE_API_KEY=dev-change-me
ARG VITE_USER_ID=demo
ENV VITE_API_URL=$VITE_API_URL VITE_API_KEY=$VITE_API_KEY VITE_USER_ID=$VITE_USER_ID
RUN npm run build

FROM nginx:1.29-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 5173
