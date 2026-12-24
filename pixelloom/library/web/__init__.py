"""内嵌前端资源（index.html / app.js / style.css）。

这里放一个 __init__.py 只是为了让打包工具把它当成普通包，
resources 通过 StaticFiles 直接从目录读取，不需要 import。
"""
