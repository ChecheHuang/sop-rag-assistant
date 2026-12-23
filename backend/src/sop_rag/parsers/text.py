import re
from functools import reduce

from sop_rag.domain.chunking import Block, Section, headed_sections

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")


def parse_text(data: bytes) -> list[Section]:
    """Markdown 與純文字共用：純文字沒有 # 標題，整份就是一個沒有章節的段落集合。"""
    return headed_sections(markdown_blocks(decode_text(data)))


def decode_text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # 台灣 Windows 的記事本舊檔常是 Big5（cp950）
        return data.decode("cp950")


def markdown_blocks(text: str) -> list[Block]:
    """標題各自成為一個 Block；連續的非空行合成一段內文，空行代表段落結束。"""
    paragraphs = re.split(r"\n\s*\n", text.replace("\r\n", "\n"))
    return [block for paragraph in paragraphs for block in _paragraph_blocks(paragraph)]


def _paragraph_blocks(paragraph: str) -> list[Block]:
    def step(blocks: list[Block], line: str) -> list[Block]:
        match = HEADING.match(line)
        if match:
            return [*blocks, Block(text=match.group(2), heading_level=len(match.group(1)))]
        if blocks and blocks[-1].heading_level is None:
            return [*blocks[:-1], Block(text=f"{blocks[-1].text}\n{line}")]
        return [*blocks, Block(text=line)]

    lines = [line.rstrip() for line in paragraph.strip().split("\n") if line.strip()]
    return reduce(step, lines, [])
