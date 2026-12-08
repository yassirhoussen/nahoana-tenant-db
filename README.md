# sw-db-lambda

A Quart-based API backend with local DynamoDB support for development and testing.

## Features

- RESTful API endpoints for clients, orders, items, categories, discounts, payments, analytics, and more
- CORS enabled for development
- Local DynamoDB integration via Docker Compose
- Custom error handling with JSON responses
- Health check endpoint
- Easily extensible with Blueprints

## Requirements

- Python 3.8+
- Docker & Docker Compose

## Setup

1. **Clone the repository:**
   ```sh
   git clone <repo-url>
   cd sw-db-lambda
   ```

2. **Install Python dependencies:**
   ```sh
   pip install -r requirements.txt
   ```

3. **Start local DynamoDB:**
   ```sh
   docker-compose up -d
   ```

4. **Run the Quart app:**
   ```sh
   python quart_app.py
   ```

## API Endpoints

- `/api/health` – Health check
- `/api/clients` – Client management
- `/api/orders` – Order management
- `/api/items` – Item management
- `/api/categories` – Category management
- `/api/discounts` – Discount management
- `/api/payments` – Payment management
- `/api/stats` – Analytics
- `/api/admin` – Admin management
- `/api/users` – User management

## Development

- All API errors return JSON with appropriate HTTP status codes.
- The root route `/` returns a 418 "I'm a teapot" error for demonstration.
- Local DynamoDB data is persisted in `./dynamodb-data`.

## Docker Compose Service

- **Service name:** `sw-lambda-local`
- **Port:** 8000
- **Memory limit:** 512MB
- **Storage size:** 1GB
- **Data persistence:** `./dynamodb-data` mapped to container

## License

MIT License