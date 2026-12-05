# pairwise-split-window-layout

## 领域

应用开发

## 主题

分屏小窗布局适配

## 说明

布局按可用宽度、变更按容器重算、播放器按尺寸重建。

## 目录

- `mobile/__init__.py`
- `mobile/splitwin.py`：15 个待实现函数，当前全部抛出 `NotImplementedError`
- `tests/test_splitwin.py`：15 个参数化用例
- `conftest.py`：把仓库根目录加入 `sys.path`

## 运行

```bash
python -m pytest -q
```

初始状态：15 个用例全部失败。
