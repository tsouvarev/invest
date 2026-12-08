from utils.selectors import (
    get_text_from_node,
    select_list_from_response,
    select_text_list_from_response,
    select_value_from_response,
    select_values_from_response,
)


class TestSelectors:
    HTML = "<table><tr><td>1</td><td>2</td><td>3</td></tr></table>"

    def test_select_value_from_response(self, mocker):
        response = self._get_response(mocker, self.HTML)
        assert select_value_from_response(response, "tr > td") == "1"

    def test_select_value_from_response_with_index(self, mocker):
        response = self._get_response(mocker, self.HTML)
        assert select_value_from_response(response, "tr > td", index=-1) == "3"

    def test_select_values_from_response(self, mocker):
        response = self._get_response(mocker, self.HTML)

        res = select_values_from_response(
            response, "tr > td:nth-child(1)", "tr > td:nth-child(2)"
        )
        assert res == ["1", "2"]

    def test_select_values_from_empty_response(self, mocker):
        response = self._get_response(mocker, self.HTML)

        res = select_values_from_response(response, "tr > td:nth-child(100)")
        assert res == [None]

    def test_select_list_from_response(self, mocker):
        response = self._get_response(mocker, self.HTML)

        res = select_list_from_response(response, "tr > td")
        assert self._get_text(res) == ["1", "2", "3"]

    def test_select_text_list_from_response(self, mocker):
        response = self._get_response(mocker, self.HTML)
        assert select_text_list_from_response(response, "tr > td") == ["1", "2", "3"]

    def _get_response(self, mocker, text):
        return mocker.Mock(text=text)

    def _get_text(self, seq):
        return [get_text_from_node(el) for el in seq]
