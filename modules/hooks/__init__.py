"""外部フック基盤。

外部サービス（Twitch など）のリアルタイムイベントを、OpenTtS の
既存の読み上げキューへ流し込むための共通基盤。

- base.py     : イベントの共通形式 (HookEvent) とアダプタの基底
- manager.py  : フック登録の永続化 (hooks.db) と流量制御 (HookGate)
- twitch.py   : Twitch チャット (IRC 匿名読み取り) アダプタ
"""
