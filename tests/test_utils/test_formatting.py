from pydantic import BaseModel

from utils.formatting import print_model_list


class TestModel(BaseModel):
    field_a: int
    field_b: int


class TestPrintModelList:
    def test_with_fields(self, capsys):
        seq = [TestModel(field_a=1, field_b=2)]

        print_model_list(seq)

        res = capsys.readouterr()
        assert res.out == ("\n         \n  1   2  \n         \n\n")

    def test_without_fields(self, capsys):
        seq = [TestModel(field_a=1, field_b=2)]

        print_model_list(seq, fields=["field_a"])

        res = capsys.readouterr()
        assert res.out == ("\n     \n  1  \n     \n\n")
