// Ponte entre o app (postMessage) e o build Unity do VLibras Player.
// Código nosso: o build Unity (LGPL-3.0) não é modificado. Ver docs/architecture.md.
//
// Segurança:
// - só aceita mensagens do app (origem exata e janela-mãe) com {tipo: "glosa", texto} válido;
// - responde só para a origem do app (nunca "*");
// - não registra nada no console (a glosa vem de conversas) e não guarda sinais em cache.
"use strict";

(function () {
  // Mesmo alfabeto de backend/src/module/gloss/normalize.py (conferido por teste).
  var GLOSS_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_&()+-[]$%{}ÀÁÂÃÇÈÉÊÍÑÓÔÕÚÜ";
  var MAX_TEXT = 2000;
  var MAX_TOKEN = 105;
  var BUILD_FILES = ["playerweb.data.unityweb", "playerweb.wasm.code.unityweb", "playerweb.wasm.framework.unityweb"];

  var appOrigin = document.querySelector('meta[name="sinalume-app-origin"]').getAttribute("content");
  var alphabet = new Set(GLOSS_ALPHABET.split(""));
  var unity = null;
  var loaded = false;
  var pending = null;

  function send(message) {
    if (window.parent !== window) {
      window.parent.postMessage(message, appOrigin);
    }
  }

  function toBool(value) {
    return value !== "False" && value !== false && value !== 0;
  }

  // Devolve a glosa em NFC, ou null se a mensagem não for exatamente {tipo: "glosa", texto: string} válida.
  function parseGloss(data) {
    if (data === null || typeof data !== "object" || Array.isArray(data)) return null;
    if (Object.getPrototypeOf(data) !== Object.prototype) return null;
    var keys = Object.keys(data);
    if (keys.length !== 2 || data.tipo !== "glosa" || typeof data.texto !== "string") return null;
    if (keys.indexOf("tipo") < 0 || keys.indexOf("texto") < 0) return null;
    var text = data.texto.normalize("NFC");
    if (text.length === 0 || text.length > MAX_TEXT) return null;
    var tokens = text.split(" ");
    for (var i = 0; i < tokens.length; i++) {
      var token = tokens[i];
      if (token.length === 0 || token.length > MAX_TOKEN) return null;
      for (var j = 0; j < token.length; j++) {
        if (!alphabet.has(token[j])) return null;
      }
    }
    return text;
  }

  function play(text) {
    unity.SendMessage("PlayerManager", "playNow", text);
  }

  window.addEventListener("message", function (event) {
    if (event.origin !== appOrigin || event.source !== window.parent) return;
    var text = parseGloss(event.data);
    if (text === null) return;
    if (loaded) play(text);
    else pending = text;
  });

  // Callbacks chamados pelo Unity (por eval, por isso o 'unsafe-eval' no CSP desta origem).
  window.onLoadPlayer = function () {
    loaded = true;
    unity.SendMessage("PlayerManager", "setBaseUrl", window.location.origin + "/bundles/BR/");
    send({ tipo: "pronto" });
    if (pending !== null) {
      play(pending);
      pending = null;
    }
  };
  window.onPlayingStateChange = function (isPlaying, isPaused, isIntervalAnimation, isLoading) {
    var playing = toBool(isPlaying);
    if (playing && !toBool(isPaused)) send({ tipo: "estado", tocando: true });
    else if (!playing && !toBool(isLoading)) send({ tipo: "estado", tocando: false });
  };
  window.CounterGloss = function (counter, total) {
    var atual = Number(counter);
    var totalNumber = Number(total);
    if (Number.isInteger(atual) && Number.isInteger(totalNumber) && atual >= 0 && totalNumber >= 0) {
      send({ tipo: "progresso", atual: atual, total: totalNumber });
    }
  };
  window.updateProgress = function () {};
  window.GetAvatar = function () {};
  window.FinishWelcome = function () {};

  // Apaga do cache do Unity qualquer sinal guardado antes (o cache revelaria as palavras usadas).
  function clearCachedSigns() {
    try {
      var request = window.indexedDB.open("UnityCache");
      request.onsuccess = function () {
        var db = request.result;
        if (!db.objectStoreNames.contains("XMLHttpRequest")) {
          db.close();
          return;
        }
        var store = db.transaction("XMLHttpRequest", "readwrite").objectStore("XMLHttpRequest");
        store.openCursor().onsuccess = function (event) {
          var cursor = event.target.result;
          if (!cursor) {
            db.close();
            return;
          }
          if (String(cursor.key).indexOf("/bundles/") >= 0) cursor.delete();
          cursor.continue();
        };
      };
    } catch (_error) {
      // Sem IndexedDB, não há o que limpar.
    }
  }

  function start() {
    clearCachedSigns();
    // Só os arquivos do build ficam em cache; sem "default", os sinais não são guardados.
    var cacheControl = {};
    BUILD_FILES.forEach(function (name) {
      cacheControl["/target/" + name] = "must-revalidate";
    });
    unity = window.UnityLoader.instantiate("gameContainer", "/target/playerweb.json", {
      compatibilityCheck: function (_instance, accept, deny) {
        if (window.UnityLoader.SystemInfo.hasWebGL) accept();
        else {
          send({ tipo: "erro", codigo: "webgl" });
          deny();
        }
      },
      Module: {
        cacheControl: cacheControl,
        print: function () {},
        printErr: function () {},
      },
    });
  }

  start();
})();
