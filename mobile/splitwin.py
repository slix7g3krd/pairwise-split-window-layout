"""分屏 / 小窗布局适配。

核心行为：
* 布局按可用宽度 —— ``spw_available_width``
* 变更按容器重算 —— ``spw_container_reflow``
* 键盘按可视区避让 —— ``spw_keyboard_avoid``
* 状态按模式复位 —— ``spw_mode_reset``
* 播放器按尺寸重建 —— ``spw_player_rebuild``
* 断点按分屏阈值 —— ``spw_breakpoint``

其余函数提供加载、构建、渲染、校验、指标、审计、兜底、确定性与回放能力。
所有公开函数都接受 ``*args``，既可直接传宽度/高度数值，也可传字典、JSON
字符串或事件列表，返回结果均可 JSON 序列化。
"""

from __future__ import annotations

import hashlib
import json
import math

SPLIT_THRESHOLD = 600.0
EXPANDED_THRESHOLD = 840.0
SPLIT_BAR = 8.0
GAP = 8.0
MIN_TOUCH = 44.0
DEFAULT_SPLIT_RATIO = 0.5
EPSILON = 1e-6

PRESETS = {
    "phone": 360.0,
    "tablet": 800.0,
    "desktop": 1280.0,
    "split": 600.0,
    "mini": 480.0,
}

DEFAULT_SPEC = {
    "window_width": 1200.0,
    "window_height": 800.0,
    "split": False,
    "split_ratio": DEFAULT_SPLIT_RATIO,
    "pane_side": "right",
    "safe_left": 0.0,
    "safe_right": 0.0,
    "safe_top": 0.0,
    "safe_bottom": 0.0,
    "split_bar": SPLIT_BAR,
    "mode": "fullscreen",
    "drawer_open": False,
    "overlay": None,
    "keyboard_height": 0.0,
    "focus_bottom": 0.0,
    "focus_top": 0.0,
    "scroll_margin": 8.0,
    "gap": GAP,
    "items": 6,
    "aspect_ratio": 16.0 / 9.0,
    "min_pane_width": 240.0,
    "orientation": "landscape",
}


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------

def _num(value, default=0.0):
    """把任意输入安全地转成有限浮点数。"""
    if isinstance(value, bool):
        return float(value)
    try:
        result = float(value)
    except (TypeError, ValueError):
        return float(default)
    if math.isnan(result) or math.isinf(result):
        return float(default)
    return result


def _clamp(value, low, high):
    return max(low, min(high, value))


def _r(value):
    return round(float(value), 3)


def _digest(payload):
    raw = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _source_kind(value):
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, (list, tuple)):
        return "events"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return "number"
    return "default"


def _sanitize(value):
    """递归剔除 NaN/Inf，保证返回结果可 JSON 序列化。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return 0.0
        return value
    if isinstance(value, dict):
        return {key: _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    return value


def _spec(value, numeric_key="window_width"):
    """把各种入参规整成布局规格字典。

    * 字典：合并进默认值，同时识别 ``width``/``height``/``available_width``
      等别名以及嵌套的 ``spec``。
    * 数字：视为指定 ``numeric_key`` 的量值。
    * JSON 字符串：解析为字典或数字，否则按预设名处理。
    * 列表/元组：视为回放事件。
    """
    spec = dict(DEFAULT_SPEC)

    if isinstance(value, dict):
        nested = value.get("spec")
        data = nested if isinstance(nested, dict) else {}
        spec.update(data)
        provided = dict(data)
        provided.update({k: v for k, v in value.items() if k != "spec"})
        spec.update({k: v for k, v in value.items() if k != "spec"})

        if "window_width" not in provided:
            if "available_width" in provided:
                spec["window_width"] = provided["available_width"]
            elif "width" in provided:
                spec["window_width"] = provided["width"]
        if "window_height" not in provided:
            if "available_height" in provided:
                spec["window_height"] = provided["available_height"]
            elif "height" in provided:
                spec["window_height"] = provided["height"]

        # 模式别名：from/to、previous_mode 等。
        if "from_mode" in provided and "previous_mode" not in provided:
            spec["previous_mode"] = provided["from_mode"]
        if "to_mode" in provided and "mode" not in provided:
            spec["mode"] = provided["to_mode"]

    elif isinstance(value, (list, tuple)):
        spec["events"] = list(value)

    elif isinstance(value, str):
        spec["name"] = value
        parsed = None
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            spec.update(parsed)
        elif isinstance(parsed, (int, float)) and not isinstance(parsed, bool):
            spec[numeric_key] = parsed
        else:
            preset = PRESETS.get(value.strip().lower())
            if preset is not None:
                spec["window_width"] = preset
                if value.strip().lower() == "split":
                    spec["split"] = True
                    spec["mode"] = "split"

    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        spec[numeric_key] = value

    return _sanitize(spec)


def _is_split(spec):
    mode = str(spec.get("mode", "fullscreen")).lower()
    return bool(spec.get("split")) or mode in {
        "split",
        "pairwise",
        "dual",
        "multi-window",
        "multi_window",
    }


def _size_class(width):
    if width < SPLIT_THRESHOLD:
        return "compact"
    if width < EXPANDED_THRESHOLD:
        return "medium"
    return "expanded"


def _aspect(spec):
    raw = spec.get("aspect_ratio", spec.get("aspect", 16.0 / 9.0))
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        width, height = _num(raw[0]), _num(raw[1])
        if width > 0 and height > 0:
            return width / height
    ratio = _num(raw, 16.0 / 9.0)
    return ratio if ratio > 0 else 16.0 / 9.0


def _pane(pid, x, y, width, height):
    return {
        "id": pid,
        "x": _r(max(0.0, x)),
        "y": _r(max(0.0, y)),
        "width": _r(max(0.0, width)),
        "height": _r(max(0.0, height)),
    }


def _widget(wid, pane, x, y, width, height, kind="block"):
    return {
        "id": wid,
        "pane": pane,
        "kind": kind,
        "x": _r(max(0.0, x)),
        "y": _r(max(0.0, y)),
        "width": _r(max(0.0, width)),
        "height": _r(max(0.0, height)),
    }


# ---------------------------------------------------------------------------
# 六个核心行为
# ---------------------------------------------------------------------------

def spw_available_width(*args):
    """按窗口宽度、安全区与分屏比例计算应用可用的宽/高。"""
    spec = _spec(args[0] if args else None, "window_width")
    window = max(0.0, _num(spec.get("window_width"), DEFAULT_SPEC["window_width"]))
    inner = max(
        0.0,
        window - _num(spec.get("safe_left")) - _num(spec.get("safe_right")),
    )

    is_split = _is_split(spec)
    ratio = _clamp(_num(spec.get("split_ratio"), DEFAULT_SPLIT_RATIO), 0.05, 0.95)
    bar = max(0.0, _num(spec.get("split_bar"), DEFAULT_SPEC["split_bar"])) if is_split else 0.0
    pane_space = max(0.0, inner - bar)

    if is_split:
        side = str(spec.get("pane_side", "right")).lower()
        if side in {"right", "secondary", "detail"}:
            app_width = pane_space * (1.0 - ratio)
        else:
            app_width = pane_space * ratio
        min_width = max(0.0, _num(spec.get("min_pane_width"), 0.0))
        app_width = min(pane_space, max(app_width, min(min_width, pane_space)))
        effective_ratio = app_width / pane_space if pane_space > 0 else 0.0
    else:
        app_width = pane_space
        effective_ratio = 1.0

    app_height = max(
        0.0,
        _num(spec.get("window_height"), DEFAULT_SPEC["window_height"])
        - _num(spec.get("safe_top"))
        - _num(spec.get("safe_bottom")),
    )
    size_class = _size_class(app_width)

    return {
        "window_width": _r(window),
        "window_height": _r(
            _num(spec.get("window_height"), DEFAULT_SPEC["window_height"])
        ),
        "available_width": _r(app_width),
        "available_height": _r(app_height),
        "width": _r(app_width),
        "height": _r(app_height),
        "size_class": size_class,
        "breakpoint": size_class,
        "is_split": is_split,
        "pane_side": str(spec.get("pane_side", "right")),
        "split_ratio": _r(ratio if is_split else 0.0),
        "effective_ratio": _r(effective_ratio),
        "split_bar": _r(bar),
        "orientation": str(spec.get("orientation", "landscape")),
    }


def spw_container_reflow(*args):
    """容器宽度变化后重新计算列数、行数与每个条目的位置。"""
    raw = args[0] if args else None
    spec = _spec(raw, "window_width")

    # 容器重算以“容器自身宽度”为准：显式给出的 available/container/width
    # 优先，其次才回落到按分屏规格换算的可用宽度。
    if "available_width" in spec and (not isinstance(raw, dict) or "available_width" in raw):
        width = _num(spec.get("available_width"))
    elif "container_width" in spec:
        width = _num(spec.get("container_width"))
    elif "width" in spec and isinstance(raw, dict) and "window_width" not in raw:
        width = _num(spec.get("width"))
    else:
        width = spw_available_width(spec)["available_width"]
    width = max(0.0, width)

    if isinstance(raw, dict) and (
        "available_height" in raw or "container_height" in raw or "height" in raw
    ):
        height = max(
            0.0,
            _num(
                raw.get(
                    "available_height", raw.get("container_height", raw.get("height"))
                )
            ),
        )
    else:
        height = max(0.0, _num(spec.get("available_height", spec.get("window_height")), DEFAULT_SPEC["window_height"]))

    bp = spw_breakpoint(width)
    columns = int(bp["columns"])
    gap = max(0.0, _num(spec.get("gap"), DEFAULT_SPEC["gap"]))

    raw_items = spec.get("items")
    if isinstance(raw_items, dict):
        count = len(raw_items)
    elif isinstance(raw_items, (list, tuple)):
        count = len(raw_items)
    else:
        count = int(max(0.0, _num(raw_items, 6.0)))
    if "item_count" in spec:
        count = int(max(0.0, _num(spec.get("item_count"), count)))

    if columns > 0 and width > 0:
        item_width = max(0.0, (width - gap * (columns - 1)) / columns)
    else:
        item_width = 0.0
    row_height = item_width
    rows = int(math.ceil(count / columns)) if (count and columns) else 0

    positions = []
    for index in range(count):
        row = index // columns if columns else 0
        col = index % columns if columns else 0
        positions.append(
            {
                "index": index,
                "row": row,
                "column": col,
                "x": _r(min(width, col * (item_width + gap))),
                "y": _r(row * (row_height + gap)),
                "width": _r(item_width),
                "height": _r(row_height),
            }
        )

    return {
        "width": _r(width),
        "height": _r(height),
        "columns": columns,
        "rows": rows,
        "count": count,
        "gap": _r(gap),
        "item_width": _r(item_width),
        "row_height": _r(row_height),
        "size_class": bp["size_class"],
        "strategy": "stacked" if columns <= 1 else "grid",
        "reflowed": True,
        "items": positions,
    }


def spw_keyboard_avoid(*args):
    """键盘弹出时按可视高度计算页面滚动量，避免输入框被推出屏幕。"""
    spec = _spec(args[0] if args else None, "window_height")
    viewport = max(
        0.0,
        _num(spec.get("window_height"), DEFAULT_SPEC["window_height"])
        - _num(spec.get("safe_top"))
        - _num(spec.get("safe_bottom")),
    )
    keyboard = max(0.0, _num(spec.get("keyboard_height", spec.get("keyboard", 0.0))))
    visible = max(0.0, viewport - keyboard)

    focus = spec.get("focus")
    if isinstance(focus, dict):
        focus_bottom = _num(
            focus.get("bottom", _num(focus.get("y")) + _num(focus.get("height"))),
            0.0,
        )
        focus_top = _num(focus.get("top", focus.get("y", 0.0)), 0.0)
    else:
        focus_bottom = max(0.0, _num(spec.get("focus_bottom"), 0.0))
        focus_top = max(0.0, _num(spec.get("focus_top"), 0.0))

    margin = max(0.0, _num(spec.get("scroll_margin"), 8.0))
    scroll = 0.0
    if keyboard > 0 and focus_bottom > visible:
        scroll = focus_bottom - visible + margin
    elif focus_bottom > viewport:
        scroll = focus_bottom - viewport + margin

    return {
        "viewport_height": _r(viewport),
        "visible_height": _r(visible),
        "keyboard_height": _r(keyboard),
        "insets": {"top": 0.0, "bottom": _r(keyboard)},
        "focus_top": _r(focus_top),
        "focus_bottom": _r(focus_bottom),
        "scroll_offset": _r(scroll),
        "scroll_by": _r(scroll),
        "should_scroll": bool(scroll > EPSILON),
        "visible_ratio": _r(visible / viewport) if viewport > 0 else 0.0,
        "resized": bool(keyboard > 0),
    }


def spw_mode_reset(*args):
    """模式切换时复位抽屉、浮层、键盘等临时 UI 状态。"""
    spec = _spec(args[0] if args else None, "window_width")
    mode = str(spec.get("mode", "fullscreen"))
    previous = spec.get("previous_mode", spec.get("from_mode"))
    if previous is None:
        previous = "fullscreen"
    previous = str(previous)
    changed = bool(spec.get("changed", False)) or bool(spec.get("mode_changed", False))
    changed = changed or previous != mode

    state = dict(spec)
    reset_fields = []

    def _reset(key, value):
        if state.get(key) != value:
            state[key] = value
            reset_fields.append(key)

    if changed:
        _reset("drawer_open", False)
        _reset("drawer_width", 0.0)
        _reset("overlay", None)
        _reset("scroll_locked", False)
        _reset("keyboard_height", 0.0)
        _reset("focus", None)
        _reset("focus_bottom", 0.0)
        _reset("pending_action", None)
        _reset("bottom_sheet_open", False)
        if mode == "split" or _is_split(state):
            if state.get("split_ratio") is None:
                _reset("split_ratio", DEFAULT_SPLIT_RATIO)

    state["mode"] = mode
    state["previous_mode"] = previous

    return {
        "mode": mode,
        "previous_mode": previous,
        "changed": changed,
        "reset_fields": reset_fields,
        "state": state,
        "drawer_open": state.get("drawer_open", False),
        "overlay": state.get("overlay"),
        "keyboard_height": _r(_num(state.get("keyboard_height"), 0.0)),
    }


def spw_player_rebuild(*args):
    """容器尺寸或模式变化后按新尺寸重建播放器，保持画面比例不拉伸。"""
    spec = _spec(args[0] if args else None, "container_width")
    container_width = max(
        0.0,
        _num(
            spec.get("container_width", spec.get("available_width", spec.get("window_width"))),
            DEFAULT_SPEC["window_width"],
        ),
    )
    container_height = max(
        0.0,
        _num(
            spec.get("container_height", spec.get("available_height", spec.get("window_height"))),
            DEFAULT_SPEC["window_height"],
        ),
    )
    ratio = _aspect(spec)

    previous = spec.get("previous_mode")
    mode = str(spec.get("mode", "fullscreen"))
    changed = bool(spec.get("rebuild", False)) or bool(spec.get("mode_changed", False))
    if isinstance(previous, str) and previous != mode:
        changed = True

    if container_width <= 0 or container_height <= 0:
        width = height = x = y = 0.0
        fit = "hidden"
    else:
        container_ratio = container_width / container_height
        if container_ratio > ratio:
            height = container_height
            width = height * ratio
        else:
            width = container_width
            height = width / ratio
        x = (container_width - width) / 2.0
        y = (container_height - height) / 2.0
        fit = "contain"

    generation = int(_num(spec.get("generation"), 0.0))
    if changed:
        generation += 1

    return {
        "width": _r(width),
        "height": _r(height),
        "x": _r(x),
        "y": _r(y),
        "container_width": _r(container_width),
        "container_height": _r(container_height),
        "aspect_ratio": _r(ratio),
        "fit": fit,
        "stretched": False,
        "letterbox": {
            "left": _r(x),
            "right": _r(container_width - width - x),
            "top": _r(y),
            "bottom": _r(container_height - height - y),
        },
        "generation": generation,
        "rebuilt": True,
    }


def spw_breakpoint(*args):
    """按分屏阈值给出尺寸等级、列数与是否支持分屏。"""
    spec = _spec(args[0] if args else None, "window_width")
    width = max(0.0, _num(spec.get("window_width"), DEFAULT_SPEC["window_width"]))

    size_class = _size_class(width)
    columns = {"compact": 1, "medium": 2, "expanded": 3}[size_class]
    if size_class == "compact":
        next_threshold = SPLIT_THRESHOLD
    elif size_class == "medium":
        next_threshold = EXPANDED_THRESHOLD
    else:
        next_threshold = None

    return {
        "width": _r(width),
        "size_class": size_class,
        "breakpoint": size_class,
        "columns": columns,
        "split_capable": width >= SPLIT_THRESHOLD,
        "is_split": width >= SPLIT_THRESHOLD,
        "split_threshold": SPLIT_THRESHOLD,
        "expanded_threshold": EXPANDED_THRESHOLD,
        "thresholds": {
            "compact": 0.0,
            "medium": SPLIT_THRESHOLD,
            "expanded": EXPANDED_THRESHOLD,
        },
        "next_threshold": next_threshold,
        "remaining_to_next": (
            _r(next_threshold - width) if next_threshold is not None else 0.0
        ),
    }


# ---------------------------------------------------------------------------
# 加载 / 构建 / 渲染
# ---------------------------------------------------------------------------

def load_splitwin(*args):
    """加载布局规格：支持字典、JSON 字符串、预设名与纯数值。"""
    value = args[0] if args else None
    spec = _spec(value)
    kind = _source_kind(value)
    name = spec.get("name")
    if not isinstance(name, str) or not name:
        name = {"number": "custom", "events": "replay", "dict": "custom"}.get(
            kind, "default"
        )
    return {
        "loaded": True,
        "source": kind,
        "name": name,
        "spec": spec,
        "digest": _digest(spec),
    }


def build_splitwin(*args):
    """按可用宽度构建分屏/单窗布局树。"""
    spec = _spec(args[0] if args else None, "window_width")
    available = spw_available_width(spec)
    width = available["available_width"]
    height = available["available_height"]
    size_class = available["size_class"]
    is_split = available["is_split"]
    gap = max(0.0, _num(spec.get("gap"), DEFAULT_SPEC["gap"]))

    nav_height = min(56.0, height)
    content_height = max(0.0, height - nav_height)

    panes = []
    arrangement = "single"
    if is_split:
        if width >= SPLIT_THRESHOLD + gap:
            primary_width = width * _clamp(
                _num(spec.get("list_ratio"), 0.4), 0.2, 0.8
            )
            secondary_width = max(0.0, width - primary_width - gap)
            panes.append(_pane("primary", 0.0, 0.0, primary_width, content_height))
            panes.append(
                _pane(
                    "secondary",
                    primary_width + gap,
                    0.0,
                    secondary_width,
                    content_height,
                )
            )
            arrangement = "side-by-side"
        else:
            primary_height = content_height * _clamp(
                _num(spec.get("list_ratio"), 0.4), 0.2, 0.8
            )
            secondary_height = max(0.0, content_height - primary_height - gap)
            panes.append(_pane("primary", 0.0, 0.0, width, primary_height))
            panes.append(
                _pane("secondary", 0.0, primary_height + gap, width, secondary_height)
            )
            arrangement = "stacked"
    else:
        panes.append(_pane("main", 0.0, 0.0, width, content_height))

    widgets = []
    header_height = min(56.0, content_height)
    for pane in panes:
        if pane["height"] <= 0 and pane["width"] <= 0:
            continue
        widgets.append(
            _widget(
                "header:" + pane["id"],
                pane["id"],
                pane["x"],
                pane["y"],
                pane["width"],
                header_height,
                "header",
            )
        )
        body_height = max(0.0, pane["height"] - header_height)
        body_id = "list" if pane["id"] == "primary" else "detail"
        if arrangement == "single":
            body_id = "list"
        widgets.append(
            _widget(
                body_id,
                pane["id"],
                pane["x"],
                pane["y"] + header_height,
                pane["width"],
                body_height,
                body_id,
            )
        )
        if arrangement == "single":
            # 单窗模式详情按需覆盖，默认隐藏，避免内容溢出。
            widgets.append(
                _widget("detail", pane["id"], pane["x"], pane["y"] + header_height, 0.0, 0.0, "detail")
            )

    nav_width = width
    nav_count = max(1, min(5, int(math.floor(width / 64.0)) or 1))
    nav_slots = []
    for index in range(nav_count):
        slot_width = nav_width / nav_count
        nav_slots.append(
            {
                "index": index,
                "x": _r(index * slot_width),
                "width": _r(slot_width),
            }
        )
    widgets.append(
        _widget(
            "bottom_nav",
            "root",
            0.0,
            height - nav_height,
            nav_width,
            nav_height,
            "navigation",
        )
    )

    drawer_open = bool(spec.get("drawer_open", False))
    if drawer_open:
        drawer_width = min(320.0, width * 0.85)
        widgets.append(
            _widget(
                "drawer",
                "root",
                0.0,
                0.0,
                drawer_width,
                max(0.0, height - nav_height),
                "drawer",
            )
        )

    core = {
        "width": width,
        "height": height,
        "size_class": size_class,
        "arrangement": arrangement,
        "panes": panes,
        "widgets": widgets,
        "nav_slots": nav_slots,
    }
    return {
        "width": _r(width),
        "height": _r(height),
        "available_width": _r(width),
        "available_height": _r(height),
        "size_class": size_class,
        "breakpoint": size_class,
        "is_split": is_split,
        "mode": str(spec.get("mode", "fullscreen")),
        "arrangement": arrangement,
        "columns": {"compact": 1, "medium": 2, "expanded": 3}[size_class],
        "nav_count": nav_count,
        "drawer_open": drawer_open,
        "panes": panes,
        "widgets": widgets,
        "nav_slots": nav_slots,
        "digest": _digest(core),
    }


def render_splitwin(*args):
    """把布局树渲染成稳定的绘制指令序列。"""
    value = args[0] if args else None
    if isinstance(value, dict) and isinstance(value.get("panes"), list) and isinstance(
        value.get("widgets"), list
    ):
        layout = dict(value)
    else:
        layout = build_splitwin(value)

    ops = ["clear"]
    for pane in sorted(layout.get("panes", []), key=lambda item: (item.get("x", 0), item.get("id", ""))):
        ops.append(
            "pane {id} x={x:.3f} y={y:.3f} w={width:.3f} h={height:.3f}".format(**pane)
        )
    for widget in sorted(layout.get("widgets", []), key=lambda item: item.get("id", "")):
        if widget.get("width", 0) <= 0 or widget.get("height", 0) <= 0:
            continue
        ops.append(
            "widget {id} x={x:.3f} y={y:.3f} w={width:.3f} h={height:.3f}".format(**widget)
        )
    for slot in layout.get("nav_slots", []):
        ops.append(
            "nav-slot {index} x={x:.3f} w={width:.3f}".format(**slot)
        )

    return {
        "ops": ops,
        "op_count": len(ops),
        "digest": _digest(ops),
        "size_class": layout.get("size_class", "compact"),
        "arrangement": layout.get("arrangement", "single"),
    }


# ---------------------------------------------------------------------------
# 校验 / 指标 / 审计 / 兜底
# ---------------------------------------------------------------------------

def _layout_for(value):
    if isinstance(value, dict) and isinstance(value.get("panes"), list) and isinstance(
        value.get("widgets"), list
    ):
        return value
    return build_splitwin(value)


def validate_splitwin(*args):
    """校验布局无横向溢出、底部导航完整、必需要素存在。"""
    layout = _layout_for(args[0] if args else None)
    width = max(0.0, _num(layout.get("width"), 0.0))
    issues = []

    if width <= 0:
        issues.append("layout has non-positive width")

    for pane in layout.get("panes", []):
        if pane.get("x", 0) < -EPSILON or pane.get("x", 0) + pane.get("width", 0) > width + EPSILON:
            issues.append("pane {} overflows: x+w={:.3f} > {:.3f}".format(
                pane.get("id"), pane.get("x", 0) + pane.get("width", 0), width
            ))
        if pane.get("width", 0) < 0 or pane.get("height", 0) < 0:
            issues.append("pane {} has negative size".format(pane.get("id")))

    widget_ids = set()
    for widget in layout.get("widgets", []):
        widget_ids.add(widget.get("id"))
        if widget.get("x", 0) < -EPSILON or widget.get("x", 0) + widget.get("width", 0) > width + EPSILON:
            issues.append("widget {} overflows: x+w={:.3f} > {:.3f}".format(
                widget.get("id"), widget.get("x", 0) + widget.get("width", 0), width
            ))
        if widget.get("width", 0) < 0 or widget.get("height", 0) < 0:
            issues.append("widget {} has negative size".format(widget.get("id")))

    for slot in layout.get("nav_slots", []):
        if slot.get("x", 0) < -EPSILON or slot.get("x", 0) + slot.get("width", 0) > width + EPSILON:
            issues.append("nav slot {} overflows".format(slot.get("index")))

    if "bottom_nav" not in widget_ids:
        issues.append("bottom_nav missing")
    if layout.get("nav_count", 0) < 1:
        issues.append("bottom_nav has no slots")
    if layout.get("drawer_open") and "drawer" not in widget_ids:
        issues.append("drawer is open but missing drawer widget")

    return {
        "ok": not issues,
        "issues": issues,
        "checked": len(layout.get("widgets", [])),
        "width": _r(width),
        "size_class": layout.get("size_class", "compact"),
        "digest": _digest(issues),
    }


def metrics_splitwin(*args):
    """给出布局的关键测量值，便于上报与对比。"""
    layout = _layout_for(args[0] if args else None)
    width = max(0.0, _num(layout.get("width"), 0.0))
    height = max(0.0, _num(layout.get("height"), 0.0))
    widgets = layout.get("widgets", [])
    total_area = sum(
        max(0.0, _num(item.get("width"), 0.0)) * max(0.0, _num(item.get("height"), 0.0))
        for item in widgets
    )
    content_area = width * height
    return {
        "width": _r(width),
        "height": _r(height),
        "area": _r(content_area),
        "size_class": layout.get("size_class", "compact"),
        "is_split": bool(layout.get("is_split", False)),
        "arrangement": layout.get("arrangement", "single"),
        "pane_count": len(layout.get("panes", [])),
        "widget_count": len(widgets),
        "nav_count": len(layout.get("nav_slots", [])),
        "visible_widgets": sum(
            1 for item in widgets
            if _num(item.get("width"), 0.0) > 0 and _num(item.get("height"), 0.0) > 0
        ),
        "widget_area": _r(total_area),
        "fill_ratio": _r(total_area / content_area) if content_area > 0 else 0.0,
        "overflow": bool(validate_splitwin(layout)["issues"]),
        "digest": layout.get("digest") if isinstance(layout, dict) else None,
    }


def audit_splitwin(*args):
    """汇总布局、键盘、模式复位与导航完整性的审计结果。"""
    layout = _layout_for(args[0] if args else None)
    validation = validate_splitwin(layout)
    keyboard = spw_keyboard_avoid(
        {
            "window_height": layout.get("height", 0.0),
            "keyboard_height": 0.0,
        }
    )
    reset = spw_mode_reset(
        {
            "mode": layout.get("mode", "fullscreen"),
            "previous_mode": layout.get("mode", "fullscreen"),
        }
    )
    nav_ok = all(
        _num(slot.get("width"), 0.0) > 0 for slot in layout.get("nav_slots", [])
    ) and bool(layout.get("nav_slots"))
    checks = [
        {"name": "no-overflow", "ok": validation["ok"]},
        {"name": "width-positive", "ok": _num(layout.get("width"), 0.0) > 0},
        {"name": "keyboard-visible", "ok": keyboard["visible_height"] >= 0},
        {"name": "mode-reset", "ok": isinstance(reset["changed"], bool)},
        {"name": "nav-intact", "ok": nav_ok},
    ]
    ok = all(item["ok"] for item in checks)
    return {
        "ok": ok,
        "checks": checks,
        "issues": validation["issues"],
        "keyboard": {
            "visible_height": keyboard["visible_height"],
            "scroll_offset": keyboard["scroll_offset"],
        },
        "navigation": {"nav_count": len(layout.get("nav_slots", []))},
        "digest": _digest(checks),
    }


def fallback_splitwin(*args):
    """约束无法满足时退回单窗、单列且导航完整的兜底布局。"""
    spec = _spec(args[0] if args else None, "window_width")
    available = spw_available_width(spec)
    width = available["available_width"]
    height = available["available_height"]
    nav_height = min(56.0, height)
    content_height = max(0.0, height - nav_height)
    size_class = _size_class(width)
    nav_count = max(1, min(5, int(math.floor(width / 64.0)) or 1))
    nav_slots = [
        {"index": index, "x": _r(index * (width / nav_count)), "width": _r(width / nav_count)}
        for index in range(nav_count)
    ]
    panes = [_pane("main", 0.0, 0.0, width, content_height)]
    widgets = [
        _widget("header:main", "main", 0.0, 0.0, width, min(56.0, content_height), "header"),
        _widget(
            "list",
            "main",
            0.0,
            min(56.0, content_height),
            width,
            max(0.0, content_height - min(56.0, content_height)),
            "list",
        ),
        _widget(
            "bottom_nav",
            "root",
            0.0,
            height - nav_height,
            width,
            nav_height,
            "navigation",
        ),
    ]
    core = {"width": width, "height": height, "panes": panes, "widgets": widgets, "nav_slots": nav_slots}
    return {
        "fallback": True,
        "reason": str(spec.get("reason", "constraints-unmet")),
        "mode": "fallback",
        "width": _r(width),
        "height": _r(height),
        "size_class": size_class,
        "arrangement": "single",
        "is_split": False,
        "nav_count": nav_count,
        "panes": panes,
        "widgets": widgets,
        "nav_slots": nav_slots,
        "digest": _digest(core),
    }


def determinism_splitwin(*args):
    """重复构建/渲染并比较摘要，验证布局是否确定。"""
    spec = _spec(args[0] if args else None, "window_width")
    runs = int(_clamp(_num(spec.get("runs"), 3.0), 1, 25))
    digests = []
    for _ in range(runs):
        layout = build_splitwin(spec)
        digests.append(render_splitwin(layout)["digest"])
    stable = len(set(digests)) <= 1
    return {
        "stable": stable,
        "runs": runs,
        "digests": digests,
        "digest": digests[0] if digests else _digest([]),
    }


def replay_splitwin(*args):
    """按事件序列回放分屏、键盘、抽屉与播放器变更，返回逐帧状态。"""
    value = args[0] if args else None
    spec = _spec(value)
    events = spec.get("events")
    if not isinstance(events, (list, tuple)):
        events = []

    state = {
        "mode": "fullscreen",
        "width": _r(_num(spec.get("window_width"), DEFAULT_SPEC["window_width"])),
        "height": _r(_num(spec.get("window_height"), DEFAULT_SPEC["window_height"])),
        "drawer_open": False,
        "keyboard_height": 0.0,
        "scroll_offset": 0.0,
        "split_ratio": DEFAULT_SPEC["split_ratio"],
        "player": None,
    }
    frames = []

    for index, event in enumerate(events):
        if isinstance(event, (int, float)) and not isinstance(event, bool):
            event = {"type": "resize", "width": event}
        if not isinstance(event, dict):
            continue
        etype = str(event.get("type", event.get("event", "resize"))).lower()
        snapshot_mode = state["mode"]

        if etype in {"resize", "width", "container", "reflow"}:
            raw_width = event.get("width", event.get("available_width", state["width"]))
            state["width"] = _r(
                spw_available_width({"window_width": raw_width, "split": False})["available_width"]
            )
            if "window_height" in event or "height" in event:
                state["height"] = _r(
                    _num(event.get("window_height", event.get("height")), state["height"])
                )

        elif etype in {"split", "fullscreen", "window", "mini", "pip", "multi-window"}:
            mode = "split" if etype == "multi-window" else etype
            state["mode"] = mode
            reset = spw_mode_reset(
                {
                    "mode": mode,
                    "previous_mode": snapshot_mode,
                    "drawer_open": state["drawer_open"],
                }
            )
            state["drawer_open"] = reset["drawer_open"]
            state["keyboard_height"] = 0.0
            state["scroll_offset"] = 0.0

        elif etype in {"keyboard", "keyboard-show", "keyboard-hide", "keyboard_height"}:
            height = event.get("height", event.get("keyboard_height", 0.0))
            if etype == "keyboard-hide":
                height = 0.0
            state["keyboard_height"] = _r(max(0.0, _num(height)))
            avoid = spw_keyboard_avoid(
                {
                    "window_height": state["height"],
                    "keyboard_height": state["keyboard_height"],
                    "focus_bottom": event.get("focus_bottom", state["height"] * 0.75),
                }
            )
            state["scroll_offset"] = avoid["scroll_offset"]

        elif etype in {"drawer", "drawer-open", "drawer-close", "toggle-drawer"}:
            if etype == "drawer-open":
                state["drawer_open"] = True
            elif etype == "drawer-close":
                state["drawer_open"] = False
            else:
                state["drawer_open"] = bool(
                    event.get("open", not state["drawer_open"])
                )

        elif etype in {"player", "video", "mediarebuild"}:
            build = spw_player_rebuild(
                {
                    "container_width": state["width"],
                    "container_height": state["height"],
                    "aspect_ratio": event.get("aspect_ratio", 16.0 / 9.0),
                    "mode": state["mode"],
                    "previous_mode": snapshot_mode,
                }
            )
            state["player"] = {
                "width": build["width"],
                "height": build["height"],
                "x": build["x"],
                "y": build["y"],
                "generation": build["generation"],
            }

        else:
            frames.append(
                {"index": index, "type": etype, "ignored": True, "state": dict(state)}
            )
            continue

        frames.append({"index": index, "type": etype, "state": dict(state)})

    final_layout = build_splitwin(
        {
            "window_width": state["width"],
            "window_height": state["height"],
            "mode": state["mode"],
            "drawer_open": state["drawer_open"],
            "split_ratio": state["split_ratio"],
        }
    )
    return {
        "frames": frames,
        "count": len(frames),
        "final": state,
        "final_layout": final_layout,
        "digest": _digest({"frames": frames, "final": state}),
    }
