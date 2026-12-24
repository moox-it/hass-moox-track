# MOOX Track per Home Assistant

[English](README.md) · [Installazione](#collegare-il-primo-veicolo) · [Aggiornamento](#aggiornare-dalla-202) · [Sensori](#come-leggere-i-sensori) · [Automazioni](#esempi-di-automazioni) · [Assistenza](#se-qualcosa-non-funziona)

Segui i veicoli sulla mappa di Home Assistant, controlla se il quadro è acceso e ricevi un avviso quando un mezzo entra in un’area MOOX.

> **[Versione 2.0.3](CHANGELOG.md)** · Se usi già la 2.0.2, [aggiorna mantenendo la configurazione](#aggiornare-dalla-202) per conservare i collegamenti alle automazioni.

## Collegare il primo veicolo

Apri [MOOX Track](https://app.moox.it) e verifica che il veicolo compaia nel tuo account. Servono Home Assistant 2025.11 o successivo e una connessione a Internet. Puoi collegare un account MOOX Track per ogni installazione di Home Assistant.

1. Da Home Assistant 2026.11, accedi come amministratore e apri [MOOX Track nel Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=moox-it&repository=hass-moox-track&category=integration). Puoi anche cercare `moox` in **Impostazioni → Marketplace**. Seleziona **Installa**.
2. Quando si apre la configurazione, inserisci l’email e la password che usi in MOOX Track. Se la finestra non compare, [aggiungi l’integrazione](https://my.home-assistant.io/redirect/config_flow_start/?domain=moox_track) da **Impostazioni → Dispositivi e servizi**.
3. Apri **MOOX Track** e seleziona il veicolo. Cerca il localizzatore **[01·TRK]** e confronta la posizione sulla mappa con quella dell’app.

**Home Assistant dalla 2025.11 alla 2026.10** · Installa il componente da [HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=moox-it&repository=hass-moox-track&category=integration). Riavvia Home Assistant e prosegui dal passaggio 2. Usa un solo metodo per gestire gli aggiornamenti.

**Installazione manuale** · Scarica il file **Source code (zip)** dalla [pagina della release](https://github.com/moox-it/hass-moox-track/releases/latest) ed estrailo. Copia la cartella `custom_components/moox_track` nella directory di configurazione di Home Assistant, mantenendo lo stesso percorso. Verifica che il file `custom_components/moox_track/manifest.json` sia presente, riavvia e prosegui dal passaggio 2.

## Come leggere i sensori

Home Assistant crea 41 entità per veicolo e ne abilita 19. Puoi attivare le altre dalla pagina del dispositivo. I dati disponibili dipendono dal localizzatore e dai collegamenti a bordo. Per esempio, un veicolo senza collegamento OBD può comunque mostrare posizione e velocità.

Se vedi **Sconosciuto** (`unknown`), controlla l’ora dell’ultima posizione nell’app MOOX Track. Anche con la mappa aggiornata, alcuni sensori possono restare senza valore.

| Sensore | Quando può mostrare `unknown` |
|---|---|
| **[02·LOC] Area geografica** | MOOX non indica in quale area si trova il veicolo oppure manca il nome dell’area. Il solo punto sulla mappa non basta per assegnare un nome. |
| **[08·LOG] Evento** | Nell’ultima posizione manca il codice evento o il codice è `0`. Per ricevere gli eventi registrati dal servizio, usa [l’automazione di ingresso](#ingresso-in-unarea-di-moox-track). |
| **[09·ALM] Allarmi** | L’ultima posizione non contiene un allarme. In questo caso si cancellano anche `alarm_code` e `alarm_label`. |
| **[10·WRN] Avvisi** | Nessuna delle tre condizioni è presente. Il sensore segnala quando il localizzatore è a riposo, risponde a una configurazione o fornisce una posizione approssimativa. |

Una zona **Casa** definita in Home Assistant e un’area di MOOX Track sono indipendenti. Il localizzatore può quindi mostrare `home` mentre **Area geografica** resta `unknown`.

Se la lettura dei veicoli o delle posizioni fallisce, le entità passano a **Non disponibile** (`unavailable`). Se fallisce solo la lettura delle aree, le posizioni continuano ad aggiornarsi e l’integrazione usa l’ultimo elenco di aree disponibile.

## Aggiornare dalla 2.0.2

Fai un backup, aggiorna i file con lo stesso metodo usato per l’installazione e riavvia Home Assistant. **Mantieni la configurazione esistente** per conservare i collegamenti alle entità. Se ti viene chiesto di accedere di nuovo, usa la stessa email. Se prima usavi solo un webhook, collega l’account dei veicoli e verifica gli ID nelle automazioni.

| Dato | Dopo l’aggiornamento | Su una nuova installazione |
|---|---|---|
| Stato dell’allarme di ingresso in un’area | `Geofenceenter` | `Enter Area` |
| Conteggio dei guasti OBD quando manca la lettura | `0` | `unknown` |
| Posizione senza stima di precisione, con filtro attivo | Accettata | Scartata, salvo eccezioni |

Puoi modificare ciascuna scelta in **Impostazioni → Dispositivi e servizi → MOOX Track → Configura**. Prima di disattivare i testi della 2.0.2, controlla le regole che confrontano lo stato dell’allarme. Durante un allarme di ingresso trovi gli attributi `alarm_code` (`geofenceEnter`) e `alarm_label` (`Enter Area`) con entrambe le impostazioni.

Sulle installazioni aggiornate, `0` può quindi indicare anche una lettura OBD mancante. Se un’automazione dipende dall’assenza di guasti, controlla questa impostazione prima di affidarti al conteggio.

Se il localizzatore invia i codici come testo, la 2.0.3 interpreta `"239"` come `Ignition Event` e `"0"` come assenza di evento. Controlla le regole che cercano il testo `Unknown Event (239)` o `Unknown Event (0)`.

## Cosa succede se cade la connessione

Una regola con il solo `to: "home"` può scattare al ripristino anche se l’auto è rimasta a casa. Specifica anche lo stato di partenza quando ti interessa un passaggio preciso.

Se l’auto **esce durante l’interruzione**, la sequenza è `home → unavailable → not_home`. Il primo esempio qui sotto perde quell’uscita. Se in MOOX Track hai associato al veicolo un’area che coincide con la zona Casa, puoi adattare il secondo esempio. Seleziona `geofenceExit` nelle opzioni e usa `geofence_exit` nel campo `event`. Aggiorna anche il nome della regola, il titolo e il messaggio.

**La regola vale per tutte le aree associate al veicolo.** Se ce n’è più di una, usa un messaggio generico come «Il veicolo è uscito da un’area MOOX». Scrivi «È uscito da Casa» solo se Casa è l’unica area associata o se hai verificato un filtro specifico per quell’area.

L’avviso può arrivare in ritardo. Se l’interruzione supera i [cinque minuti di recupero](#eventi-in-ritardo) previsti dal cloud MOOX, puoi perderlo. Il campo `serverTime` indica di solito quando MOOX ha ricevuto il dato. Il mezzo potrebbe aver attraversato il confine prima.

Anche una soglia di velocità o un allarme basato sull’attributo `alarm_code` possono scattare di nuovo al ripristino. Per ignorare quel primo aggiornamento, aggiungi una condizione **Modello** con questa espressione.

```jinja
{{ trigger.from_state is not none and trigger.from_state.state != 'unavailable' }}
```

La condizione esclude anche i cambiamenti avvenuti durante il guasto. Lascia passare `unknown`, lo stato normale del sensore quando manca un allarme.

## Esempi di automazioni

In **Strumenti per sviluppatori → Stati** cerca il veicolo. Copia gli ID delle tue entità e il valore dell’attributo `moox_id` del localizzatore. Qui il veicolo di esempio si chiama ProvaUno e ha ID `101`.

Crea un’automazione vuota, apri **Modifica in YAML** e incolla un solo blocco. Sostituisci l’ID di esempio e salva. Gli avvisi compaiono nelle **Notifiche** di Home Assistant. Quando la regola scatta, apri la traccia dell’automazione per verificare quali azioni sono state eseguite.

### Uscita dalla zona Casa

La regola scatta quando il veicolo passa da Casa a un punto fuori da tutte le zone attive di Home Assistant. Un passaggio diretto da Casa a un’altra zona, per esempio Ufficio, resta escluso.

```yaml
alias: "Auto uscita di casa"
triggers:
  - trigger: state
    entity_id: device_tracker.provauno_01_trk
    from: "home"
    to: "not_home"
actions:
  - action: persistent_notification.create
    data:
      title: "Uscita da casa"
      message: "L’auto ha lasciato la zona Casa."
```

### Ingresso in un’area di MOOX Track

Nell’[app MOOX Track](https://app.moox.it) verifica che l’area sia associata al veicolo e abilita l’avviso in **Allarmi e avvisi**. In Home Assistant apri **MOOX Track → Configura → Eventi** e seleziona `geofenceEnter`. L’evento di ingresso `moox_track_event` contiene `type: geofenceEnter` e `event: geofence_enter`. La regola usa l’ID del veicolo, quindi funziona anche se lo rinomini. Riceverai un avviso per ogni area associata in cui entra.

Sostituisci `101` con il tuo ID. Se in **Strumenti per sviluppatori → Eventi** il campo `device_moox_id` è un numero, scrivilo senza virgolette. Se è una stringa, mantieni le virgolette. Quando il veicolo è registrato in Home Assistant, l’evento include anche `device_id`, l’identificativo interno di Home Assistant. Puoi mantenere le regole che usano `device_moox_id`.

```yaml
alias: "Ingresso del veicolo in un’area MOOX"
triggers:
  - trigger: event
    event_type: moox_track_event
    event_data:
      event: geofence_enter
      device_moox_id: 101
actions:
  - action: persistent_notification.create
    data:
      title: "Ingresso in area"
      message: "{{ trigger.event.data.device_name }} ha raggiunto un’area MOOX."
```

### Allarme di movimento

Questa regola scatta quando il sensore **[09·ALM] Allarmi** passa a `Movement`. Due allarmi consecutivi con lo stesso stato producono un solo avviso. La riga `not_from: "unavailable"` evita di ripetere l’avviso quando torna la connessione. Esclude anche un allarme iniziato durante l’interruzione e ancora attivo al ripristino.

Per sapere se il mezzo è in movimento, usa il sensore binario **[05·MOV] Movimento**.

```yaml
alias: "Allarme di movimento del veicolo"
triggers:
  - trigger: state
    entity_id: sensor.provauno_09_alm_allarmi
    to: "Movement"
    not_from: "unavailable"
actions:
  - action: persistent_notification.create
    data:
      title: "Allarme di movimento"
      message: "Il localizzatore ha segnalato un allarme di movimento."
```

## Posizioni ed eventi

### Frequenza di aggiornamento

Home Assistant legge le posizioni ogni 30 secondi. Il localizzatore può inviarle con una frequenza diversa, secondo il modello e le impostazioni. Puoi aumentare l’intervallo in **Configura**. Se attivi gli eventi, Home Assistant li controlla ogni 30 secondi anche quando allunghi l’intervallo per le posizioni. Per cambiare gli avvisi del dispositivo usa MOOX Track sul [web](https://app.moox.it), su [Android](https://play.google.com/store/apps/details?id=moox.mooxtrack&hl=it) o su [iOS](https://apps.apple.com/it/app/moox-track/id1505287138).

### Filtro GPS

Se imposti **Soglia di errore GPS** a 25 metri, il filtro scarta una posizione con un’incertezza di 150 metri. La mappa conserva l’ultimo punto accettato, se disponibile. In questo caso il localizzatore mostra `moox_fix_retained: true`. Abilita **[91·DIA] Ora fix** per sapere quando è stato rilevato quel punto. Accensione, movimento e allarmi possono già riferirsi a una lettura più recente. Imposta la soglia a `0` per disattivare il filtro.

Per accettare anche una posizione imprecisa durante un allarme, aggiungi `alarm` sia in **Attributi personalizzati** sia in **Eccezioni al filtro GPS**. L’eccezione vale solo quando arriva un valore per quell’attributo.

### Eventi in ritardo

Un mezzo può perdere il segnale e trasmettere insieme più avvisi. Home Assistant controlla gli ultimi cinque minuti su `app.moox.it` e gli ultimi 30 secondi sui server personalizzati delle vecchie installazioni. Due eventi distinti nello stesso punto GPS possono far scattare due avvisi.

Al riavvio, il componente aspetta che Home Assistant abbia attivato le automazioni. Se la selezione degli eventi è rimasta la stessa, la lettura riparte dall’ultimo controllo salvato e recupera al massimo cinque minuti. Se disattivi e riattivi gli eventi, la raccolta riparte da quel momento.

Per evitare doppioni l’integrazione conserva fino a 1.024 coppie di ID veicolo ed evento. Se una risposta supera questo limite o contiene un evento senza ID, l’integrazione inoltra gli eventi e riprende la lettura dal controllo successivo senza rileggere quell’intervallo. In questi casi un avviso può ripetersi o arrivare troppo tardi per essere recuperato.

## Se qualcosa non funziona

| Sintomo | Verifica |
|---|---|
| Manca un veicolo | Controlla che l’account usato in Home Assistant veda quel veicolo nell’app. I nuovi veicoli compaiono alla lettura successiva. |
| La posizione sembra ferma | Confronta l’ora del punto con quella nell’app. Controlla `moox_fix_retained` e la soglia GPS. Se il dispositivo omette la precisione, puoi disattivare **Richiedi la precisione quando il filtro è attivo**. |
| Il sensore dell’area è sconosciuto | Apri **Le tue zone** per quel veicolo in MOOX Track. Verifica che accanto al nome dell’area compaia **Assegnata**. La mappa mostra anche aree visibili solo a livello di account. |
| Manca un avviso di ingresso | Verifica che l’evento compaia in MOOX Track. In **Strumenti per sviluppatori → Eventi** ascolta `moox_track_event` e confronta `device_moox_id` con il numero nell’automazione. |

### Assistenza e riservatezza

Per problemi di accesso o per una verifica sul tuo veicolo, rivolgiti all’[assistenza MOOX](https://moox.it/domande-frequenti-faq/). Evita di inviare password e token.

Le [segnalazioni su GitHub](https://github.com/moox-it/hass-moox-track/issues) sono **pubbliche**. Per un problema dell’integrazione, indica le versioni di Home Assistant e MOOX Track, i passaggi per riprodurlo, il risultato atteso e quello ottenuto.

Per un solo veicolo, scarica la diagnostica dal menu del **dispositivo**. Nella sezione MOOX trovi gli indicatori tecnici di quel mezzo. La diagnostica dell’**integrazione** riepiloga tutti i veicoli. Prima di pubblicare file, registri o schermate, rimuovi credenziali, indirizzi email, nomi, targhe, identificativi e coordinate.

Home Assistant si autentica sul cloud MOOX e legge i dati dei veicoli. L’integrazione non invia comandi ai mezzi. Home Assistant conserva le credenziali nella configurazione e può registrare le posizioni nella cronologia. Proteggi l’accesso all’istanza e ai backup.

## Rimuovere MOOX Track

Se vuoi solo aggiornare, [mantieni la configurazione](#aggiornare-dalla-202). Per rimuovere l’integrazione, fai un backup e controlla quali automazioni usano le sue entità.

1. In **Impostazioni → Dispositivi e servizi → MOOX Track**, apri il menu della configurazione e seleziona **Elimina**.
2. Se hai usato il Marketplace, conferma la disinstallazione quando Home Assistant te lo propone. Con HACS, rimuovi il componente da HACS. Per un’installazione manuale, elimina solo la cartella `custom_components/moox_track`.
3. Riavvia Home Assistant dopo la rimozione manuale o se richiesto.

[Note di versione](CHANGELOG.md) · [Test di compatibilità](https://github.com/moox-it/hass-moox-track/tree/main/tests#readme) · [MOOX SRLS](https://moox.it) · [Licenza Apache 2.0](LICENSE) · [Attribuzioni](NOTICE)
