from tidewatch.lab_collect import eligible
from tidewatch.lab_page import page


def test_scope():
    for code,name in [("300001","普通"),("600001","ST样本"),("600001","*ST样本"),("600001","")]:
        assert not eligible(dict(code=code,name=name))
    assert eligible(dict(code="000001",name="普通"))


def test_private_navigation():
    home = '<head><title>市场</title></head><body><header class="site"><nav class="main site-nav"></nav></header></body>'
    result = page(home,{"name":"</script><script>alert(1)"})
    assert result.count('href="/research/lab/"') == 1
    assert result.count('aria-current=') == 2
    assert "</script><script>alert(1)" not in result
    assert 'href="/follow/"' in result and 'href="/taoguba/"' in result
