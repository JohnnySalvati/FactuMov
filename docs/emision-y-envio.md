# FactuMov — Emisión con CAE y envío

> Parte de la documentación de FactuMov. El mapa completo está en
> [`docs/README.md`](README.md); las reglas de trabajo, en
> [`CLAUDE.md`](../CLAUDE.md).

## Emisión con CAE (2026-08-27)
`POST /invoice-templates/{id}/emit` le pide el CAE a ARCA y guarda la factura; el `GET
/{id}/preview` de al lado dice qué saldría sin emitir nada. Tablas `invoices` e
`invoice_lines` (migración `3610e7b47b8a`), la mitad que faltaba de `wsfe.py`, y las pantallas
`/modelos/:id/emitir`, `/facturas` y `/facturas/:id`.

**Es lo único irreversible hacia afuera que hace la app.** Con `ARCA_ENV=prod`, cuando el
endpoint contesta 201 hay un comprobante con validez legal a nombre de un CUIT real, y no
existe camino de vuelta: se deja sin efecto con una nota de crédito, que FactuMov no emite.
Casi todo lo de abajo sale de esa asimetría.

### Dos códigos heredados de Balance360 estaban mal
Lo encontró la primera emisión de prueba contra homologación, no un test: ARCA rechazó una
factura B con el código **10243** ("El campo Condicion IVA receptor no es valido para la clase
de comprobante informado"). Preguntándole a ARCA su propia tabla —`FEParamGetCondicionIvaReceptor`—
aparecieron dos errores que venían de Balance360 y que **ningún test podía ver**, porque los
tests comparaban el enum contra sí mismo:

| | Valía | Para ARCA ese código es | Es |
|---|---|---|---|
| `CondicionIva.FINAL` | 6 | Responsable Monotributo | **5** |
| `CondicionIva.MONOTRIBUTO` | 13 | Monotributista Social | **6** |

O sea que el nombre y el código decían cosas distintas. No era teórico: con `FINAL = 6`, la
factura B a un consumidor final —el caso más común que existe, y la mitad de las facturas B de
`tests/samples/`— la rechazaba ARCA. Con 5, la autoriza.

- **El cambio no toca la base.** La columna guarda el **nombre** del miembro
  (`Enum(CondicionIva)` sin `values_callable`), no su valor, así que no hubo migración. Lo que
  sí cambia es el número que viaja en el JSON, y por eso `api/types.ts` se corrigió a la par.
- **Y arrastró la tabla de letras.** Un receptor "Responsable Monotributo" es de clase
  `A/ALEY/C` para ARCA, no `B/C`: es la Ley 27.618. Ver *La letra del comprobante se deduce*.
- **Hay un test que fija los cuatro valores contra la tabla de ARCA**, que es lo único que
  hubiera atajado esto antes. Un enum que se compara solo consigo mismo siempre cierra.
- **Balance360 tiene los mismos valores**, y esto es una pista de que allá puede estar
  declarando la condición equivocada del receptor. Sin revisar.

### Verificado contra ARCA homologación — 2026-08-27
No es SOAP mockeado: son CAE de verdad, emitidos con la deducción de la letra y el enum de la
app, o sea el mismo camino que sigue el botón.

| Emisor → Receptor | Letra | Resultado |
|---|---|---|
| Inscripto → Inscripto | A | CAE `86350816969306` |
| Inscripto → Monotributo | A | CAE `86350816969495` |
| Inscripto → Exento | B | CAE `86350816969500` |
| Inscripto → Consumidor final | B | CAE `86350816969526` |

Con concepto "servicios" y su período, e importes con centavos (2 × 1234,56). El CUIT
`20182810674` **no tiene puntos de venta dados de alta en homologación** —`FEParamGetPtosVenta`
contesta 602— y aun así el punto de venta 1 emite: en homo ARCA no valida eso.

### Los importes: `services/invoice_totals.py`
Port de `Invoice.iva_breakdown` de Balance360, sacado del modelo ORM y convertido en función
pura sobre datos planos. Lo necesitan tres lugares que no comparten tipo —el request a WSFE,
el `Invoice` que se guarda y el PDF que viene después—, y colgarlo del modelo lo ataba al
último.

- **Se redondea cada subtotal por alícuota y recién después se suma.** ARCA valida que
  `ImpTotal == ImpNeto + ImpIVA + ImpTrib + ImpOpEx + ImpTotConc` con dos decimales exactos.
  Sumando en alta precisión y redondeando al final, algunos casos se van un centavo — y el
  rechazo de WSFE no nombra el redondeo por ningún lado. Hay un test parametrizado que fija la
  invariante para las tres letras.
- **`ROUND_HALF_UP` y no el `ROUND_HALF_EVEN` de Python.** El banquero es mejor
  estadísticamente y no es lo que hace ninguna calculadora: una diferencia de un centavo contra
  lo que el cliente sacó a mano es una llamada telefónica.
- **La C no lleva array `Iva`** y su `ImpNeto` es el `ImpTotal`. Mandarlo —aunque sea con
  alícuota 0— es un rechazo. La B **sí** lo lleva aunque no discrimine IVA en el impreso: no lo
  muestra, pero lo declara.
- **En la C se ignora la alícuota que tenga cargada la línea.** Un modelo que quedó al 21% de
  cuando el emisor era responsable inscripto no le puede inventar IVA a una factura C.

### La factura emitida es lo contrario del modelo
`Invoice` repite tres campos que `InvoiceTemplate` deliberadamente no guarda, y no es una
incoherencia: es la misma regla —"no guardes lo que podés deducir"— dando resultados opuestos
según si el dato describe una **intención** o un **hecho**.

- **`voucher_type` es columna acá y propiedad allá.** En el modelo se deduce para que no quede
  vieja: el día que un cliente se inscribe en IVA, sus modelos tienen que pasar de B a A solos.
  En la factura, deducirla sería el bug — la letra la fijó ARCA ese día, y recalcularla mañana
  reescribiría un comprobante ya emitido.
- **Los importes se guardan.** Son derivables de las líneas, pero lo que vale no es lo que la
  fórmula dé mañana sino lo que ARCA autorizó: el CAE cubre **esos** números.
- **El emisor y el receptor están copiados campo por campo.** Las FK quedan para navegar y para
  el scoping. Sin la copia, que un cliente corrija su domicilio reescribiría el PDF de todas las
  facturas que ya se le mandaron — y su documento y su condición frente al IVA son además parte
  de lo que ARCA autorizó. **El mail es la excepción y se lee en vivo** — ver *Mandar la factura
  por email*.
- **Las líneas no guardan neto ni IVA**, aunque la factura guarde sus totales. Es la misma
  distinción: el total es el hecho autorizado; el importe de la línea es una multiplicación
  exacta de dos números que están al lado. Lo que puede cambiar es el reparto por alícuota, y
  eso es justamente lo que sí está guardado.
- **No hay `update` ni `delete`**, ni en el CRUD ni en el router, y la ausencia es la decisión.
  El router contesta 405. Una factura emitida no se corrige.
- **`(fiscal_identity_id, pos, voucher_type, number)` es único**, el mismo invariante que ARCA
  sostiene de su lado.
- **Ni `fiscal_identities` ni `customers` se pueden borrar si tienen facturas** (NO ACTION por
  default, mapeado a los `InUseError` que ya existían). `template_id` sí es `SET NULL`: el
  modelo es procedencia, no dependencia, y el del año pasado tiene que seguir siendo borrable.

### La transacción se sostiene abierta durante la llamada a ARCA
Contra lo que hace el resto del proyecto —el registro commitea antes de mandar el mail, la
verificación de delegación commitea antes del SOAP— y a propósito. Lo que hay que serializar es
la **secuencia entera**: preguntar el último número, pedir el CAE para el siguiente y guardar el
resultado. Un candado que se suelte en el medio no protege nada, y dos emisiones simultáneas del
mismo punto de venta tomarían el mismo número. El precio es una conexión tomada unos segundos,
en una operación que se hace unas pocas veces por mes.

- **`pg_advisory_xact_lock` sobre `(fiscal_identity_id, pos, voucher_type)`**, con la clave
  derivada de un `blake2b` — `hash()` no sirve, Python lo aleatoriza por proceso. Es el mismo
  mecanismo que el de `arca_tickets`, con la diferencia de que este tiene que sobrevivir a la
  llamada a ARCA.
- **El CAE se loguea apenas ARCA contesta, antes de tocar la base.** Es la red de seguridad del
  único momento verdaderamente peligroso de la app: entre que ARCA autoriza y que el commit
  termina, la factura existe para el fisco y no existe para nosotros. Si el insert fallara, ese
  renglón es lo único que permite reconstruirla a mano.
- **409 si falta la delegación, 409 si el número ya estaba tomado, 502 si ARCA no contestó.**
  Tres remedios distintos: ir a ARCA, reintentar, esperar. El detalle de ARCA no se propaga —
  mismo criterio que en `verify-delegation`— y queda en el log, que acá importa más que en
  ningún otro lado.

### La pantalla de confirmación
`/modelos/:id/emitir` es una **ruta propia** y no un diálogo dentro del modelo. Un botón
"Emitir" al lado de "Guardar cambios" es, en un celular, un dedo mal apoyado y una factura de
verdad.

- **Con cambios sin guardar, emitir no se ofrece (2026-08-28).** En su lugar aparece
  "Descartar cambios", y el link vuelve recién cuando el modelo está guardado o los cambios
  quedaron descartados. Pedido por Miguel el 2026-08-28, y con razón: emitir le pide el
  `preview` al **servidor**, así que emitiría el modelo guardado y no el que se está viendo —
  y al volver, la pantalla se remonta y recarga del backend, o sea que lo editado no se
  ignora, **se pierde**. Hasta ese día eso lo advertía un renglón de texto chico debajo de un
  botón verde grande, que es poca defensa para una diferencia entre lo que se ve y lo que se
  emite; en un celular, ninguna. Es el mismo criterio que puso a la confirmación en una ruta
  aparte: cuando la consecuencia es irreversible, la garantía es estructural y no un cartel
  que hay que leer.
  - **Se compara contra el formulario tal como está guardado, serializando los dos.** El
    original se guarda al cargar —el **mismo** objeto sembrado, no otra pasada de
    `fromTemplate`, porque `newLine` numera las `key` con un contador que avanza y dos
    siembras nunca son iguales— y se reemplaza por lo enviado después de cada PATCH exitoso.
    Deshacer a mano lo que uno cambió vuelve a habilitar emitir, que es lo correcto: ahí ya no
    hay nada que guardar ni que descartar.
- **Y sin cambios tampoco se ofrece guardar (2026-08-28).** El botón "Guardar cambios" no
  aparece hasta que hay uno. Es la otra mitad de lo mismo: un modelo abierto y no tocado no
  tiene nada que guardar, y ofrecerlo igual le pregunta al usuario si quiere guardar unos
  cambios que no hizo — que es la forma más barata de hacerlo dudar de si los hizo. Apagado
  sería medio arreglo: el botón seguiría siendo lo primero que se ve al final del formulario,
  donde ahora se ve "Emitir esta factura", que es lo que de verdad se va a hacer con un modelo
  que ya está como tiene que estar. Va con un guard en el `onSubmit` y no solo con el botón
  ausente: un `<form>` con un solo campo de texto se envía igual apretando Enter, y ese PATCH
  vacío dejaría un "Guardado." sobre un guardado que no ocurrió.
- **No es un `window.confirm`.** Hay que mostrar la letra, el destinatario y el importe exacto,
  y eso no entra en un diálogo del sistema — que además bloquea el hilo, no se puede estilar, y
  queda suprimido si el usuario marcó "no mostrar más". Mismo criterio que el borrado de las
  tarjetas.
- **Los importes salen del `preview` del backend**, no de la cuenta del editor. Las dos dan lo
  mismo hoy; la diferencia es que este número es el que se va a declarar, y dos cuentas capaces
  de discrepar justo en esa pantalla no valen lo que ahorran.
- **Las cuatro fechas pueden llegar dictadas** desde la grilla de modelos, colgadas de la query
  (`?fecha=&desde=&hasta=&vence=`): es la segunda mitad de "emitir alquiler desde el 1 de agosto
  hasta el 31". Lo que el comando hablado **no** cambia es que esta pantalla exista y que el
  botón lo siga apretando el dedo — la voz llena el formulario y ahorra la parte reversible del
  camino, nada más. La pantalla avisa cuando las fechas vinieron del dictado, porque con hoy
  puesto por default se ve exactamente igual. Ver *Frontend → Dictado por voz*.
- **Y con la voz prendida, la pantalla se lee sola en voz alta** (2026-08-28): letra, punto de
  venta, emisor, cliente, importe y las cuatro fechas, las dictadas y las que puso la app. Es
  la confirmación de un acto irreversible dicha por el otro canal, así que se lee entera y se
  lee siempre —también cuando se llegó tocando— y termina en `blocked_reason` si lo hay, que
  es lo que hay que resolver. Se lee **una vez**, al aparecer: corregir después una fecha ya
  tiene su propia respuesta hablada, y releer todo en cada retoque termina con el usuario
  apagando la voz.
- **El `preview` avisa antes de apretar** cuando falta la delegación (`blocked_reason`), en vez
  de dejar que el botón falle con un 409.
- **`if (busy) return` además del `disabled` del botón.** El `disabled` cubre el click y no el
  Enter en un campo del formulario, y un segundo submit en vuelo son dos facturas.
- **La fecha del comprobante se puede elegir, con hoy puesto por default** (2026-08-27). Hasta
  ese día no se podía, con el argumento de que emitir es un acto de hoy. El argumento se cae solo
  en el caso que lo motivó: se factura el viernes, se carga el lunes, y el papel tiene que decir
  viernes. Lo que sigue siendo cierto es que el 99% de las veces la fecha es hoy, así que el
  campo viene lleno y nadie lo toca.
  - **Los límites los pone ARCA y son tres, de tres fuentes distintas.** La ventana alrededor de
    hoy —±5 días corridos para productos, ±10 para servicios, y "productos y servicios" cuenta
    como servicios— la fija el concepto, y sale de `emission_date_bounds` en `services/emission.py`.
    El tercero solo lo conoce ARCA: **la numeración de un punto de venta no puede retroceder en el
    tiempo**, así que la fecha tampoco puede ser anterior a la del último comprobante autorizado
    de esa serie.
  - **La ventana la calcula el backend y viaja en el `preview`** (`date`, `min_date`, `max_date`),
    no la pantalla. Es el mismo argumento que el de los importes: si la calcularan las dos, el
    campo podría ofrecer una fecha que el servidor rechaza, y el borde de la ventana es
    exactamente donde eso pasaría.
  - **Los dos rechazos son 422 y no 502**, y son la única excepción a que el detalle de ARCA no
    se propague: es sobre lo que el usuario eligió, no sobre cómo estamos armados. El de la
    numeración se chequea en `wsfe.py` con la fecha que ya trae `FECompUltimoAutorizado`, o sea
    sin una llamada extra, y el mensaje **nombra esa fecha** — el rechazo real de ARCA es el
    código 10016, que no la dice y llega después de haber pedido un CAE.
  - **`get_last_voucher_number` pasó a ser `get_last_voucher`** y devuelve número y fecha. Los
    dos salen de la misma respuesta y los dos son lo que esa respuesta implica sobre el
    comprobante que se está por pedir.
  - **El default de hoy se arma con `isoDate` y no con `toISOString()`.** El segundo devuelve
    **UTC**: en Argentina, de las 21:00 en adelante ya es el día siguiente allá, así que una
    factura emitida un jueves a la noche saldría propuesta con fecha del viernes. Es el mismo
    error de un día que `formatDate` evita en la otra dirección, y acá pega sobre la fecha de un
    comprobante fiscal.
- **El período y el vencimiento aparecen solo si el modelo es de servicios**, con el mes en
  curso puesto por default. Los tres van juntos o no va ninguno: el schema lo valida, y qué
  hacen falta lo decide el concepto, que el schema no ve y el router sí.

### Modelos con los precios en dólares (2026-12-01, migración `b7d2e4f8a613`)
Un modelo puede tener los precios cargados en dólares (`invoice_templates.currency = USD`).
**La factura sale igual en pesos**: al emitir se pide la cotización del día y cada precio
unitario se multiplica por ella. A ARCA viaja `MonId=PES`, como siempre.

- **Por qué no emitir en `DOL`.** WSFE admite comprobantes en moneda extranjera con su
  `MonCotiz`, pero eso cambia el comprobante (el total impreso pasa a estar en dólares),
  obliga a consultar la cotización oficial de ARCA y le complica la contabilidad al que la
  recibe. Lo que se pidió es cargar el contrato en dólares una vez y facturar en pesos.
- **La cotización se carga al emitir, no en el modelo.** Es del día, no del modelo. Lo que el
  modelo guarda es `last_exchange_rate`, la última que se usó, solo como propuesta: la
  pantalla de emitir la pone en el campo y el usuario la corrige. El servidor **no** la usa de
  relleno: sin cotización en el request, `/emit` contesta 422. Aplicar sola una cotización
  vieja sería emitir por un importe que nadie confirmó.
- **Se redondea cada precio unitario, no el total** (`services/emission.peso_lines`). Así
  las líneas impresas suman el total que autoriza ARCA. El costo es que el total en pesos
  puede diferir en centavos de "total en dólares × cotización".
- **La factura guarda la cotización** (`invoices.exchange_rate`) y el PDF la imprime al pie
  de los totales. Los precios de las líneas y los totales guardados ya están en pesos.
- **El preview recalcula con lo que se tipea** (`GET /preview?exchange_rate=`), con medio
  segundo de respiro, y el botón de emitir espera a que el total en pesos que se ve sea el de
  la cotización que se va a mandar.
- Cambiar la moneda en el editor **no convierte** los precios cargados: no hay cotización
  en ese momento, y el que pasa a dólares tiene que escribir los US$ que cobra.

## Mandar la factura por email (2026-08-27)
`GET /invoices/{id}/pdf` y `POST /invoices/{id}/send`, con `services/invoice_pdf.py`, el
template `templates/invoice.html`, adjuntos en `services/email.py` y la columna
`invoices.sent_at` (migración `49023933c5a4`). Cierra la funcionalidad #5 y con ella el
circuito completo: importar un PDF, guardar el modelo, emitir y mandar.

Dependencias nuevas: `weasyprint` (HTML → PDF), `segno` (el QR) y `jinja2` **declarado
explícitamente** — ya venía como transitiva de `fastapi[standard]`, y depender de la
transitiva de otro paquete es una rotura esperando el día que ese paquete la saque.

### El PDF se genera al vuelo, no se guarda
Es determinístico: sale de columnas que no cambian nunca. Guardarlo sería una copia más de un
dato que ya está, con su propio almacenamiento y su propia forma de quedar vieja frente a una
corrección del template. Cuesta unas décimas de segundo y se pide pocas veces.

- **El template no hace cuentas ni navega relaciones.** Todo llega resuelto y formateado desde
  `invoice_pdf.py`, porque los importes que van al papel son los que ARCA autorizó y no algo
  que se calcule al imprimir. Y como el `Invoice` ya trae copiadas las dos partes, el PDF de
  una factura de hace un año sale hoy idéntico — que es la otra mitad del motivo por el que
  esas columnas existen.
- **`StrictUndefined` y `autoescape`.** Lo primero para que una variable mal escrita explote
  en vez de imprimir vacío: en un comprobante fiscal, un campo que desaparece en silencio es
  peor que un error. Lo segundo porque el nombre y el domicilio del cliente son texto que
  cargó una persona.
- **El import de weasyprint va adentro de la función.** Al importarse carga las librerías GTK
  del sistema, y en una máquina sin ellas el import falla: arriba del módulo se llevaría
  puesta la app entera al arrancar en vez de solo esta operación. Mismo criterio que
  `EmailSettings` y el `lifespan` de `main.py`.
- **El template es un paquete (`factumov/templates/`) y se lee con `importlib.resources`**, no
  con una ruta relativa a `__file__`: así sigue funcionando desde un wheel, donde el paquete
  puede no estar desplegado en el disco. Verificado: el `.html` viaja adentro del wheel.
- **El QR lleva los tipos que ARCA espera.** `cuit`, `nroDocRec` y `codAut` van como números
  y `importe` como float. Un string donde va un número se ve igual y el validador de ARCA lo
  rechaza — es la clase de error que ningún test superficial encuentra, así que el suyo
  decodifica el payload y chequea los tipos.
- **Los importes se formatean a mano y no con `locale`.** `setlocale` es global del proceso y
  depende de que el sistema tenga `es_AR`, que en un contenedor no pasa.
- **Una sola copia, no las tres de "Comprobantes en línea".** El original electrónico es uno;
  duplicado y triplicado son del papel.
- **`inline` y no `attachment` en el endpoint del PDF**: en el celular abre el visor del
  navegador, que es lo que uno quiere antes de mandarlo. Bajarlo sigue estando a un toque.

### La factura emitida se ve, se comparte y se manda desde tres íconos (2026-09-07)
Abajo del detalle hay una fila de íconos (`.action-icons` en `index.css`), no tres botones de
ancho completo apilados:

- **🧾 Ver el PDF** — un `<a target="_blank">` al endpoint del PDF. La cookie de sesión viaja
  sola porque el proxy de Vite deja todo en el mismo origen.
- **📤 Compartir el PDF** — abre la hoja nativa de "compartir con…" de Android/iOS (WhatsApp,
  Drive, Gmail). Es el camino para mandarle el comprobante a alguien que **no es** el cliente
  de la ficha —un contador, un socio— sin pasar por el envío por email.
- **✉️ Mandar por email** — el mismo `POST /invoices/{id}/send` de siempre.

Lo que cada botón decía con texto —la casilla de destino, "mandar de nuevo", "este cliente no
tiene email"— vive ahora en el `title`/`aria-label` (`emailTitle`) y en las notas que quedan
debajo de la fila.

Sobre el **📤 Compartir**:

- **Web Share API, no un link.** `navigator.share({ files: [...] })` comparte el archivo de
  verdad; compartir la URL dejaría al otro lado con un link que pide sesión —el router de
  `invoices` está entero detrás de `get_current_user` y no hay link público de la factura—.
  El front hace un `fetch` crudo del endpoint del PDF (no `api.get`, que parsea JSON), arma un
  `File` y lo pasa.
- **No se puede "compartir directo a WhatsApp".** La hoja nativa no se puede apuntar a una app
  de antemano y `wa.me` solo lleva texto, nunca un adjunto. Por eso hay un solo botón de
  compartir y no uno por app.
- **El ícono solo aparece si el navegador puede.** `CAN_SHARE_FILES` se resuelve una vez con
  un `canShare` de prueba: `true` en Chrome/Android y Safari iOS 15+ (también como PWA),
  `false` en el escritorio. Ahí no se renderiza y quedan dos íconos.
- **`navigator.share` consume la activación del toque.** Si el `render_pdf` del backend tardara
  segundos, el navegador rechazaría el share; como tarda décimas, alcanza. El `catch` ignora
  el `AbortError` (el usuario canceló la hoja) y para todo lo demás muestra un cartel que
  manda a "Ver el PDF".

### El nombre de fantasía del emisor (2026-09-04, migración `e9b4d1c76a20`)
El renglón grande de arriba del comprobante es cómo se llama el **negocio**, que no siempre es
cómo se llama el contribuyente: "La Violeta" factura a nombre de Salvati Miguel Ángel, y el
papel tiene que decir las dos cosas. Es lo mismo que hace Balance360, donde ese renglón sale de
`Entity.name` y la razón social de la identidad fiscal. Hasta esta unidad FactuMov imprimía
`issuer_name` **dos veces**: el renglón existía en el CSS y repetía la razón social.

- **Va en `FiscalIdentity` y no en una tabla nueva.** Balance360 tiene ese nombre en `Entity`
  porque ahí `Entity` responde "¿en los libros de quién va este movimiento?" y agrupa varias
  identidades fiscales. FactuMov no lleva libros —ver *Desviaciones deliberadas* en
  [`modelo-de-datos.md`](modelo-de-datos.md), punto 5— así que traer la tabla para colgarle un
  `String(150)` sería importar el concepto contable entero por un campo.
- **Se copia a la factura al emitir**, como el resto de los `issuer_*` y al revés que el mail
  del cliente. El criterio es el de siempre: esto **se imprime**. Leerlo en vivo de la ficha
  haría que cambiarle el nombre al negocio reescriba el encabezado de todas las facturas ya
  emitidas y mandadas.
- **Nullable en las dos tablas, y el template cae en la razón social.** "No tiene nombre de
  fantasía" es el caso más común —el monotributista que factura con su propio nombre— y es la
  verdad de todas las filas anteriores a la migración. Como el fallback imprime `issuer_name`,
  una factura vieja con `NULL` sale hoy exactamente igual que antes. Guardar una copia del
  `name` para evitar el `NULL` diría que el usuario eligió llamarse igual, que es distinto de
  no haber elegido nada, y dejaría dos columnas para sincronizar en cada corrección.
- **No viene del padrón y no viaja a ARCA.** ARCA conoce la razón social; cómo se llama el
  local es una decisión comercial que no está registrada en ningún lado, así que
  `FiscalIdentityLookup` no lo trae y lo carga siempre el usuario. Y el request de WSFE
  identifica al emisor por CUIT, no por nombre: esto es del impreso, nada más.
- **El schema convierte `"  "` en `None`.** El formulario que se dejó vacío manda la cadena
  vacía; guardarla diría que el negocio se llama `""`. El renglón saldría igual —el fallback de
  Jinja también se dispara con `""`— pero la fila mentiría y la detección de cambios de la
  pantalla vería un cambio donde no lo hubo.

### Enviar sí se puede repetir
Es lo contrario de emitir, y por eso esta pantalla **no** tiene confirmación. Reenviar es
legítimo y frecuente —el cliente dice que no le llegó— así que no hay ninguna guarda contra el
segundo envío: `sent_at` se pisa y ya.

- **`sent_at` es la marca del último envío, no un historial.** La pregunta que la pantalla
  contesta es "¿esto ya se mandó?". Un historial de reenvíos sería una tabla para una pregunta
  que nadie hace; si algún día se hace, eso sí es una tabla y no una columna más.
- **El mail del cliente no se copia al emitir** (2026-08-27, migración `b2d5f80c3e17`). Es la
  excepción a que el receptor esté copiado campo por campo, y la excepción tiene la misma raíz
  que la regla. Las otras cuatro columnas congelan un **hecho fiscal**: son lo que ARCA autorizó
  y lo que salió impreso. El mail no se imprime, no viaja a ARCA y no es parte de nada
  autorizado — es a dónde entregar el PDF, o sea una pregunta sobre **hoy**.
  - **Copiarlo producía un callejón sin salida.** Una factura emitida cuando el cliente todavía
    no tenía dirección se quedaba sin dirección para siempre: el aviso mandaba a cargarla en la
    ficha, cargarla no cambiaba nada, y una factura emitida tampoco se puede editar. La única
    salida era emitir de nuevo, que es la única equivocación cara que se puede cometer en esta
    app.
  - **`Invoice.customer_email` es ahora una propiedad** que lee `customer.email`, y la columna
    pasó a llamarse **`sent_to`**: la dirección a la que salió el **último** envío, `NULL` si
    nunca se mandó. Es el compañero de `sent_at` y sí es una copia — a dónde fue este envío es un
    hecho, y que el cliente cambie de casilla después no puede reescribirlo.
  - Consecuencia: `crud/invoice.py` trae el cliente con `joinedload` en las dos lecturas. Sin
    eso, listar N facturas son N queries más.
  - El `downgrade` de la migración restituye la forma y no los datos, como el de `cf79c4f7610c`:
    las direcciones de las facturas nunca enviadas se van, y no se pueden re-deducir porque el
    cliente pudo haber cambiado de mail.
- **No es acuse de recibo**, y la pantalla lo dice: significa que el servidor de mail lo
  aceptó, no que el cliente lo haya abierto. Eso necesitaría un proveedor con webhooks.
- **503 si el mail no sale, con un texto que aclara que la factura está emitida igual.** El
  error es del envío y no de la emisión; confundirlos haría que alguien vuelva a emitir, que
  es la única equivocación cara que se puede cometer acá.
- **409 si el cliente no tiene email**, con el link a su ficha. Es un dato que falta, no un
  error del servidor.
- **El mail usa `send_email` y no la versión best effort**: es el producto del request. Misma
  regla que el resto — ver *El fallo de SMTP se ve*.
- **`Attachment` recibe los bytes, no una ruta.** El único adjunto que manda FactuMov se
  genera al vuelo y nunca toca el disco, así que un archivo temporal sería basura que alguien
  tiene que acordarse de limpiar.
- **"Sin enviar" es la única marca en la grilla de facturas**, con el mismo criterio que el
  "Sin verificar" de las identidades fiscales: es el único pendiente que puede tener una
  factura ya emitida, y sin eso habría que entrar a cada una para encontrar la que falta.

### El CC vive en la ficha del cliente (2026-08-31, migración `c1d7e9a4b820`)
`customers.cc_emails` es un array de Postgres con las direcciones que reciben una copia cada
vez que se le manda una factura a ese cliente —el contador, el gestor—. El `email` sigue
siendo el destinatario principal (el `To`); esto es solo el `Cc`.

- **Se lee en vivo al enviar, igual que `email`.** A quién copiar es una pregunta sobre el
  envío que se está por hacer, no un hecho de la emisión: por eso no se copia a la factura y
  `sent_to` sigue registrando solo el `To`. `Invoice.customer_cc_emails` es una propiedad que
  lee la relación, como `customer_email`.
- **Un array y no una tabla.** Es una lista corta que se edita entera desde la ficha, no
  tiene historia y nadie la consulta al revés. El `server_default` en `{}` deja sin CC a las
  filas anteriores a la columna, que es la verdad.
- **El schema limpia el CC**: minúsculas, sin espacios, sin repetidos y sin el destinatario
  principal —copiar en `Cc` la misma dirección que va en el `To` le manda el mail dos veces—.
  El router filtra el `To` otra vez por si el mail cambió después de cargar el CC. Tope de 5:
  el endpoint de envío ya tiene rate limit por usuario, pero sin tope sería una forma de
  mandar un mail a 50 buzones por factura.
- **`send_email` agrega solo la cabecera `Cc`.** `send_message` deduce los destinatarios de
  `To`/`Cc`/`Bcc` cuando no se le pasa `to_addrs`, así que la cabecera alcanza para que las
  copias se entreguen.
- **La UI del cliente es una lista de inputs, no un campo con comas.** En el celular, separar
  direcciones con comas se escribe y se corrige mal. La pantalla de la factura muestra "con
  copia a …" al lado del botón de mandar, para que se sepa a quién más le llega.

### El texto del mail vive en el modelo (2026-09-01, migración `d7f3b0c81a95`)
`invoice_templates.email_subject` y `email_body`: el asunto y el cuerpo con los que se manda la
factura emitida de ese modelo. **Es del plan Pro**, y `null` en las dos columnas —el estado de
todo modelo que nadie personalizó— significa "el mail de FactuMov", que es el que la app viene
mandando desde siempre.

- **Va en el modelo y no en la factura**, o sea que se lee en vivo al enviar. Es la misma
  decisión que el mail del cliente y el CC, y por el mismo motivo: qué decirle al destinatario
  es una pregunta sobre el envío que se está por hacer, no un hecho fiscal que ARCA autorizó.
  La consecuencia es la que uno espera — corregirle una falta de ortografía al modelo arregla
  también los reenvíos de lo que ya se emitió — y el precio también: `invoices.template_id` es
  `SET NULL`, así que borrar el modelo devuelve sus facturas al texto por default. No hay dónde
  buscarlo, y no hace falta: el default dice lo mismo.
- **Dos columnas y no una.** El asunto es lo que el destinatario ve en la lista de su casilla y
  el cuerpo es lo que lee al abrir; se escriben por separado y **caen en el default por
  separado**. El que solo quiso cambiar el cuerpo conserva el asunto que arma la app, que lleva
  el número del comprobante y la razón social — que es justamente lo que hace falta para
  encontrar el mail entre cien.
- **Es texto fijo: no hay variables.** Nada de `{cliente}` ni `{total}`. Una plantilla hay que
  enseñarla, se rompe en silencio con una llave mal cerrada y el resultado sale para afuera con
  el nombre del emisor puesto. Lo que hace que el mail no quede genérico no es la plantilla sino
  el adjunto: el número, el importe y el CAE están en el PDF, que va siempre. Si algún día hace
  falta, agregar variables es compatible hacia atrás; sacarlas no.
- **`""` se guarda como `null`.** Un `<textarea>` vacío no manda `null`, y las dos cosas
  significan lo mismo: quien borra el campo pide volver al texto de la app, no mandar un mail en
  blanco. Lo normaliza el schema, y por eso el frontend puede tener un solo `string` en el
  formulario en vez de `string | null`.
- **El plan se chequea dos veces y en dos lugares distintos**, porque son dos preguntas: el
  router del modelo corta el guardado con un 402, y el endpoint de envío decide qué texto sale.
  Un Free con un texto guardado de cuando era Pro lo conserva y manda el default. Ver
  *Monetización → El texto del mail es el único límite que se aplica dos veces*.
- **`_custom_email_text` mira el modelo antes que el plan.** `entitlements` son dos `COUNT`, y
  preguntarlos primero se los cobraría a todos los envíos para contestar sobre un texto que en
  la enorme mayoría no existe.
- **Se lee antes del `commit`**, junto con el PDF y los importes: después la sesión expira los
  objetos y tocar `invoice.template` sería una query nueva sobre una transacción que se cerró a
  propósito.

### El pie de FactuMov (2026-09-01)
El mail por default termina en una firma que dice que FactuMov existe, que hay un plan gratis y
dónde está. **Es el único texto de la app dirigido a alguien que no es usuario**: el que lo lee
es el cliente del que facturó, o sea alguien que muy probablemente también emite facturas. El
mail se manda igual, así que es el lugar más barato que tiene el producto para hacerse conocer.

- **Linkea a la app y no a la landing de InSoft.** Al que acaba de recibir una factura le sirve
  "yo también puedo emitir las mías", y esa respuesta es FactuMov. La landing presenta a la casa
  y sus tres productos: le pide al lector que primero averigüe cuál de los tres es para él, que
  es un paso más para perder a alguien que ya estaba a un click. Además vive fuera de este repo
  y sin git, y un mail enviado no se puede corregir. La casa igual aparece: el dominio dice
  `insoft.net.ar`.
- **La URL sale de `APP_BASE_URL`**, la misma de la que cuelgan el link de confirmación y el de
  reset, y va sin path: en texto plano un dominio suelto se lee y se recuerda mejor que uno con
  `/registro` colgando, y el que llega sin cuenta cae en el login, que tiene su "Creá una" a la
  vista.
- **Dice el número del plan Free, y lo lee de `FREE_MONTHLY_INVOICES`.** "Gratis" a secas es la
  clase de promesa que se lee como mentira el día que el usuario choca el quinto comprobante.
  El número sale de la constante porque es política comercial y va a cambiar.
- **Va detrás de `-- `** (RFC 3676), que es lo que hace que los clientes de mail lo traten como
  firma —muchos lo pintan en gris o lo pliegan— en vez de como parte del mensaje. La diferencia
  entre un pie y una trampa.
- **Está adentro de `default_invoice_body` y no se agrega al final del envío.** Es lo que hace
  que no exista ninguna rama donde haya que acordarse de ponerlo o de sacarlo: el que manda el
  texto de la app lo lleva —Free o Pro— y el que escribió el suyo sale tal como lo escribió. A
  un cuerpo propio no se le agrega nada: sería meterle una línea que no puso en un mail que va
  con su nombre y su factura adentro.
- **Sacarlo es escribir el texto propio**, o sea la función Pro. No hay un interruptor aparte, y
  no hace falta: el editor muestra el pie en el placeholder, así que quien no lo quiere lo ve
  antes de que salga y sabe exactamente qué hacer. Nadie se entera de este pie por un cliente
  suyo.

### `/facturas` no es la grilla de tarjetas
Es una pila de links con tres datos por renglón: qué comprobante, a quién y por cuánto. La
grilla existe para pantallas donde se entra a un elemento **y se lo elimina**, y donde alcanza
el nombre para reconocerlo. Acá no se elimina nada y un solo dato no alcanza. Sigue sin ser una
`<table>`: es lo que la tabla se volvía en angosto, sin el `<thead>` escondido ni el
`data-label` en cada celda.

