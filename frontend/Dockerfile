FROM node:22-alpine

# TODO(Phase 2): Replace dev server image with a multi-stage production build.

WORKDIR /app

COPY package*.json ./
RUN npm install

COPY . .

EXPOSE 5173

CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
