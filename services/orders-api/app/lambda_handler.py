"""AWS Lambda entrypoint. Wraps the FastAPI app so API Gateway can call it."""

from mangum import Mangum

from app.main import app

handler = Mangum(app, lifespan="auto")
