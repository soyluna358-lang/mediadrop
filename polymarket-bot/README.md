# Ocho agentes para Polymarket

| # | Agente | Qué hace |
|---|---|---|
| 1 | Escáner | Busca mercados de los últimos 14 días. No puede comprar |
| 2 | Volumen | Descarta volumen que parece artificial y mira hacia qué lado va el dinero |
| 3 | Riesgos | Descarta reglas poco claras, liquidación dudosa y libros de órdenes extraños |
| 4 | Asignación | Decide cuánto invertir |
| 5 | Ejecutor | El único que compra y vende |
| 6 | Guardián | Vende una posición si cae un 20 % y lo cierra todo al llegar al límite total |
| 7 | Beneficios | Vende una posición cuando gana un 25 % |
| 8 | Registro | Anota cada compra y venta (`informe` las exporta a CSV) |

Son programas con reglas fijas, no una IA que improvisa: ante los mismos datos deciden siempre lo mismo.

## Límites que no se pueden relajar

- Máximo 3 posiciones abiertas.
- Máximo la mitad del saldo en un mercado. Por defecto se usa el 25 % (5 $ de 20 $).
- Se cierra todo al perder el 25 % del capital, o antes si dijiste una cantidad menor. Después no compra más.

Un stop-loss **no garantiza** el precio de venta: un mercado puede saltar de 0,60 a 0 de golpe. Por eso hay
una reserva activada por defecto: el bot nunca invierte más de lo que aceptas perder. Los demás valores se
cambian en `polybot/config.py`.

## Lo que debes saber antes

- **No hay prueba de que esta estrategia gane dinero.** Seguir el flujo comprador es una idea razonable, no una
  ventaja demostrada. Pruébala en papel durante semanas.
- El análisis de volumen detecta señales; no puede demostrar que el dinero sea real.
- **Si el bot está apagado, no hay stop-loss.** Necesita un ordenador encendido y con internet.
- **Argentina:** la justicia ordenó en marzo de 2026 bloquear Polymarket en todo el país. No deposites sin confirmar antes
  que la situación legal haya cambiado.
- Polymarket no permite operar desde algunos países. El bot lo comprueba y no compra si estás en uno.
- Usa una billetera solo para el bot. Si vendes a mano en ella, sus cuentas dejarán de cuadrar.
- Las comisiones del registro son estimadas; para impuestos usa el historial de Polymarket.

## Paso a paso

### 1. Instalar (Python 3.11 o posterior)

```bash
cd polymarket-bot
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Probar sin dinero

```bash
python -m polybot configurar papel   # pregunta cuánto aceptas perder
python -m polybot papel
python -m polybot informe papel      # en otra ventana
```

### 3. Conectar una billetera nueva

Los nombres de los menús de Polymarket pueden haber cambiado.

1. Comprueba en las condiciones de Polymarket que puedes operar desde tu país.
2. Crea una billetera **nueva y vacía** (por ejemplo, un perfil nuevo de MetaMask). Apunta la frase de
   recuperación en papel. No uses la billetera donde guardas tus ahorros.
3. Entra en https://polymarket.com escribiendo tú la dirección y regístrate con esa billetera. Completa
   la activación para operar que te pida la web.
4. En tu perfil de Polymarket copia la **dirección de tu cuenta**. No es la misma que la de MetaMask.
5. En MetaMask, en los detalles de la cuenta, exporta la **clave privada**. Quien la tenga puede llevarse todo.
6. Crea el archivo `.env` en tu ordenador y pega ahí los dos datos:

   ```bash
   cp .env.example .env
   chmod 600 .env                 # solo Mac y Linux
   ```

   `.env` está excluido de git. **No pegues la clave en ningún chat, tampoco en el de Claude.**
7. Comprueba la conexión. Esta orden no compra nada:

   ```bash
   python -m polybot billetera
   ```
8. Usa el botón de depósito de Polymarket. Empieza con una cantidad pequeña y repite el paso 7 para ver el saldo.

### 4. Operar con dinero real

```bash
python -m polybot configurar real    # pregunta cuánto aceptas perder; sin esto no arranca
python -m polybot real               # pide escribir una frase de confirmación
```

Para salir de todo: para el bot con Ctrl+C y ejecuta `python -m polybot cerrar-todo real`.

Si un mercado se resuelve a tu favor, comprueba en la web que el cobro esté reclamado.

## Pruebas

```bash
python -m pytest
```
