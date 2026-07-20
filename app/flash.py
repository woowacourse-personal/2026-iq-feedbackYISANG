from fastapi import Request


def flash(request: Request, message: str, category: str = "success") -> None:
    """다음 페이지 렌더링 때 한 번 보여줄 메시지를 세션에 저장한다.

    category: success | info | error
    """
    request.session["flash"] = {"message": message, "category": category}
