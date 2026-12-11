FROM node:22-slim

ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app

# Prvo zavisnosti (keširan sloj), pa kod.
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

# Pregledač zove API direktno, pa se adresa ugrađuje pri build-u (vidi web/lib/api.ts).
ARG NEXT_PUBLIC_API_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
RUN npm run build

EXPOSE 3000
CMD ["npx", "next", "start", "-H", "0.0.0.0", "-p", "3000"]
