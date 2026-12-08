from funcy import first, lmap
from httpx2 import Response
from lxml import etree

parser = etree.XMLParser(recover=True)


def select_value_from_response(
    response: Response, css_selector: str, *, index: int = 0
) -> str:
    nodes = select_list_from_response(response, css_selector)
    return get_text_from_node(nodes[index])


def select_values_from_response(
    response: Response, *css_selectors: str
) -> list[str] | None:
    tree = etree.fromstring(response.text, parser)
    list_of_nodes = map(tree.cssselect, css_selectors)
    return [get_text_from_node(first(nodes)) for nodes in list_of_nodes]


def select_text_list_from_response(response: Response, css_selector: str) -> list[str]:
    nodes = select_list_from_response(response, css_selector)
    return lmap(get_text_from_node, nodes)


def select_list_from_response(
    response: Response, css_selector: str
) -> tuple[etree._Element, ...]:
    tree = etree.fromstring(response.text, parser)
    return tree.cssselect(css_selector)


def get_text_from_node(n) -> str | None:
    if n is None:
        return None
    return n.text and n.text.strip()
