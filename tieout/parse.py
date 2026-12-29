"""보고서 원문(XML)을 제목, 글, 표의 행으로 바꾼다."""
import html
import re

from lxml import etree

SPACE = re.compile(r"[\s\u3000\xa0]+")
# 공시 원문에는 '<당기>'나 'R&D'처럼 태그가 아닌 기호가 그대로 들어 있기도 하다.
# 그대로 두면 뒤따르는 표가 통째로 한 문단에 묶이므로, 진짜 태그가 아닌 것은 글자로 바꾼다.
NOT_TAG = re.compile(r"<(?!/?[A-Z][A-Z0-9-]*\s*/?>|[A-Z][A-Z0-9-]*\s+[\w:-]+\s*=|!--)")
NOT_ENTITY = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9A-Fa-f]+);)")

# 표의 칸에 붙은 영어 이름 안에 따옴표가 그대로 들어 있으면 태그가 깨져 뒤의 내용을 통째로 잃는다. 쓰지 않는 속성이라 지운다.
ENG = re.compile(r'\sENG="[^<\n]*?"(?=\s+[A-Z][\w-]*="|\s*/?>)')
NAMED = re.compile(r"<([A-Z][A-Z0-9-]*)([^<>]*)>")
TAG = re.compile(r"</?[A-Z][A-Z0-9-]*\s*/?>|<[A-Z][A-Z0-9-]*\s+[\w:-]+\s*=[^<>]*>|<!--.*?-->", re.S)
LETTERS = re.compile(r"[^가-힣0-9]+")


class Unread(Exception):
    """원문을 끝까지, 제대로 읽지 못했다. 빠진 채로 검토하면 있는 근거를 없다고 하게 되므로 멈춘다."""


def clean(el):
    return SPACE.sub(" ", "".join(el.itertext())).strip()


def decode(xml_bytes):
    m = re.search(rb'encoding="([\w-]+)"', xml_bytes[:200])
    text = xml_bytes.decode(m.group(1).decode() if m else "utf-8", "replace")
    text = re.sub(r"<\?xml.*?\?>", "", text, count=1).replace("&cr;", " ")
    # '<STS>'처럼 태그 모양이지만 닫는 태그가 한 번도 없는 것은 글자이다. 태그로 읽으면 그 뒤의 표가 흐트러진다.
    closed = set(re.findall(r"</([A-Z][A-Z0-9-]*)\s*>", text))
    return NAMED.sub(lambda m: m[0] if m[1] in closed or m[2].endswith("/") else "&lt;" + m[0][1:], text)


def parse(text):
    """(문서, 파서가 찾은 태그 오류 목록)"""
    text = NOT_ENTITY.sub("&amp;", NOT_TAG.sub("&lt;", ENG.sub("", text)))
    parser = etree.XMLParser(recover=True, huge_tree=True, encoding="utf-8")
    return etree.fromstring(text.encode("utf-8"), parser), list(parser.error_log)


def check(text, blocks, errors=()):
    """읽은 것이 원문과 같은지 본다. 원문에서 태그만 지운 글과 blocks를 한글과 숫자만 남겨 처음부터 끝까지 맞대고, 하나라도 다르면 Unread를 낸다.
    글자가 모두 있어도 태그 오류가 있으면 표의 칸이 어긋났을 수 있어 역시 Unread를 낸다."""
    want, got = LETTERS.sub("", html.unescape(TAG.sub("", text))), LETTERS.sub("", "".join(t for _, t in blocks))
    if want != got:
        at = next((i for i, (a, b) in enumerate(zip(want, got)) if a != b), min(len(want), len(got)))
        raise Unread(f"원문을 끝까지 읽지 못했습니다. 한글과 숫자 {len(want):,}자 가운데 {len(got):,}자를 읽었고, 처음 어긋난 곳은 '{want[max(0, at - 15):at + 15]}' 근처입니다.")
    if errors:
        raise Unread(f"원문을 제대로 읽지 못했습니다. 글자는 모두 읽었지만 태그가 {len(errors)}군데 깨져 있어 표의 칸이 어긋났을 수 있습니다. 처음 깨진 곳은 {errors[0].line:,}번째 줄입니다.")


def to_blocks(xml_bytes):
    """제목(title), 문단(text), 표의 각 행(row)을 문서 순서대로 만든다. 표의 칸은 ' | '로 잇는다. 제대로 읽지 못했으면 Unread를 낸다."""
    blocks, text = [], decode(xml_bytes)

    def add(kind, text):
        if text:
            blocks.append((kind, text))

    def walk(el):
        if not isinstance(el.tag, str):
            return
        tag = el.tag.upper()
        nested = any(x is not el for x in el.iter("TR"))  # 정정 보고서는 표의 칸 안에 표가 또 들어 있다
        if tag == "TR" and not nested:
            cells = [clean(c) for c in el if isinstance(c.tag, str)]
            add("row", " | ".join(cells) if any(cells) else "")
        elif tag in ("TITLE", "P", "SPAN", "COVER-TITLE") and not nested:
            add("title" if tag == "TITLE" else "text", clean(el))
        else:
            for part in (el.text, *(x for child in el for x in (child, child.tail))):
                if isinstance(part, str):  # 표나 문단 밖에 그냥 놓인 글자
                    add("text", SPACE.sub(" ", part).strip())
                elif part is not None:
                    walk(part)

    root, errors = parse(text)
    walk(root)
    check(text, blocks, errors)
    return blocks


# 정기보고서의 정해진 제목. 주석 안에도 '26. 배당금'처럼 번호가 붙은 제목이 있어 번호만 보고 끊으면 안 된다.
NOTES_START = re.compile(r"3\.\s*연결재무제표\s*주석|5\.\s*재무제표\s*주석")
NOTES_END = re.compile(r"4\.\s*재무제표|6\.\s*배당에\s*관한\s*사항")


def in_notes(blocks):
    """블록마다 재무제표 주석 안에 있는지."""
    out, inside = [], False
    for kind, text in blocks:
        if kind == "title" and NOTES_START.fullmatch(text):
            inside = True
        elif kind == "title" and NOTES_END.fullmatch(text):
            inside = False
        out.append(inside)
    return out


def narrative(blocks):
    """블록마다 서술인지. 표의 행과 재무제표 주석의 글은 근거로 쓰고, 나머지 글(서술)은 쓰지 않는다.
    서술은 같은 문장을 여러 곳에 옮겨 적으므로 서로 같다는 것이 근거가 되지 않는다."""
    return [kind == "text" and not noted for (kind, _), noted in zip(blocks, in_notes(blocks))]
