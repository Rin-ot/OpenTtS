# 🔊 OpenTtS

OpenTtSは誰でも利用できるオープンソースの読み上げボットです。

---

## ♻️ 公開中のボットを使用する

１． サーバーに追加する  

**[ここ](https://r.r7x.jp/opentts)** から、現在公開中のOpenTtSをサーバーに導入できます。

２． 権限を設定する

<img src="http://r7x.jp/opentts/verify_permission.png" width=400></img>

※権限設定のうち、**管理者**の権限は必須ではありません。

３． 読み上げを使用する

読み上げてほしいテキストチャンネルで **`読み上げ開始`** と送信するか、 **`/vc`** コマンドを使用すると自動で読み上げが開始されます。

#### 自動接続

`/autoconnect on` を実行すると、そのテキストチャンネルと実行者が接続しているボイスチャンネルがペアで登録され、以後そのテキストチャンネルへの投稿で Bot が自動で接続して読み上げを始めます (投稿者本人が登録ボイスチャンネルにいる場合のみ)。無効化は `/autoconnect off` です。状態は `/setting` でも確認できます。

---

## 🔗 外部フック (Twitch コメント読み上げ)

外部サービスのリアルタイムな発言を、そのまま読み上げキューへ流し込む機能です。

- `/hook add` — フックを登録します。例: `/hook add source:twitch target:<チャンネル名> voice:gTTS:0`
- `/hook remove` / `/hook on` / `/hook off` / `/hook list` — 解除・有効化・無効化・一覧
- `/hook name` — 発言者の名前の読み上げを切り替えます (登録時に `read_name` でも指定可。オフにすると本文だけを読み上げます)

Bot がボイスチャンネルに接続している間だけ読み上げます。流量制御として、Bot アカウントや `!` 始まりのコマンドの除外、同一ユーザーの連投クールダウン (3秒)、キュー上限 (10件) がかかります。

現在対応しているソースは Twitch のみです。Twitch チャットへは IRC で匿名 (読み取り専用) 接続するため、開発者アプリや OAuth 認可は不要で、任意の公開チャンネルを指定できます。ただし匿名ログインは Twitch の公式ドキュメントに明記された仕様ではないため、将来仕様が変わる可能性があります。

---

## 🔨 セルフホスト（自己環境で実行）

１． 実行環境を構築する  

```bash
$ python3 -m venv OpenTtS_venv
$ source OpenTtS_venv/bin/activate
(OpenTtS_venv) $ python3 -m pip install -r requirements.txt
```

２． OpenTtS本体を実行する

```bash
(OpenTtS_venv) $ python3 main.py
```

### ⚠️ 注意

OpenTtSは以下各種音声合成エンジン・ライブラリを使用しています。  
これらを別プロセスで稼働させるか、サードパーティ製APIを使用しない場合読み上げに問題が生じることがあります。  
>  
１． [gTTS](https://pypi.org/project/gTTS/) (Google Text-to-Speach)  
２． [VOICEVOX](https://voicevox.hiroshiba.jp/) (© Hiroshiba Kazuyuki)  
３． [COEIROINK](https://coeiroink.com/) (© [Shirowanisan](https://x.com/shirowanisan))  
４． [Open JTalk](https://open-jtalk.sourceforge.net/) *本リポジトリ内ではapt版を使用 (© [名古屋工業大学](https://www.nitech.ac.jp/))