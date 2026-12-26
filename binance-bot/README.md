# Ocho agentes para Binance (solo modo de prueba)

**Esta versión no puede usar dinero real**: solo conoce los precios públicos y la red de pruebas de Binance.

| # | Agente | Qué hace |
|---|---|---|
| 1 | Escáner | Busca las monedas contra USDT con más volumen. No puede comprar |
| 2 | Volumen | Descarta volumen sospechoso y exige más compras que ventas y precio sobre su media semanal |
| 3 | Riesgos | Descarta monedas recientes, movimientos bruscos y libros de órdenes extraños |
| 4 | Asignación | Decide cuánto invertir: 40 % del saldo por operación (8 $ de 20 $) |
| 5 | Ejecutor | El único que compra y vende |
| 6 | Guardián | Vende si una posición cae un 5 % y lo cierra todo al llegar al límite total |
| 7 | Beneficios | Vende cuando una posición gana un 8 % |
| 8 | Registro | Anota cada compra y venta (`informe` las exporta a CSV) |

Límites que no se pueden relajar: 3 posiciones, la mitad del saldo por moneda y cierre total al perder el 25 %
(o antes, si dijiste menos). Los demás valores están en `cripto/config.py`.

## Lo que debes saber

- **No hay prueba de que esta estrategia gane dinero.** Entre comisiones y redondeos, cada compra y venta de 8 $
  cuesta alrededor de un 1 % o más.
- El cierre al perder el 25 % es un objetivo, no una garantía: una caída brusca puede superarlo.
- Las monedas suelen caer a la vez, así que tener varias no protege mucho.
- **Si el bot está apagado, no vigila nada.**
- Con 20 $ no compra Bitcoin, BNB ni otras monedas donde el redondeo se comería demasiado.

## Uso en Windows

**Lo más fácil:** doble clic en `INICIAR.bat` (20 $ ficticios, cierre total al perder 5 $) y en `INFORME.bat` para ver
los resultados. Lo que sigue es para hacerlo a mano o con otras cantidades.

Solo necesita Python 3.11 o posterior; no hay que instalar nada más. Desde esta carpeta:

### 1. Decir cuánto aceptas perder

```powershell
python -m cripto configurar papel
```

### 2. Modo papel: precios reales, órdenes simuladas

```powershell
python -m cripto iniciar papel
python -m cripto informe papel       # en otra ventana
```

Ctrl+C lo para. `python -m cripto cerrar-todo papel` vende todo.

### 3. Modo testnet (opcional): órdenes auténticas, dinero ficticio

1. Entra en https://testnet.binance.vision con una cuenta de GitHub y genera una clave **HMAC**.
2. Copia `.env.example` como `.env` y pega ahí la clave y el secreto. No los pegues en ningún chat.
   No pongas nunca claves de tu cuenta real de Binance.
3. Ejecuta:

```powershell
python -m cripto configurar testnet
python -m cripto iniciar testnet
```

Los precios de testnet no son reales: sirve para comprobar que las órdenes funcionan, no para medir ganancias.
Binance la borra más o menos una vez al mes; si pasa con posiciones abiertas, borra `testnet.db` y configura de nuevo.

## Pruebas

```bash
pip install pytest
python -m pytest
```
