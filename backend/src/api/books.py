import json
from pathlib import Path

from api.schema import ContentType, EndpointResponse
from router.http_router import HTTPRouter

DATABASE_PATH = Path(__file__).parent.parent / "database"

router = HTTPRouter()


@router.get("")
def get_books() -> EndpointResponse:
    books_data = DATABASE_PATH / "books.json"
    with books_data.open("r", encoding="utf-8") as file:
        books = json.load(file)
        return EndpointResponse(content_type=ContentType.JSON, data=books)
