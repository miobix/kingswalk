# Plant brief for alarm rationalization

The plant makes two liquid products, G and H, from gaseous reactants A, C, D and E in a continuous process with five
units: reactor, condenser, vapour-liquid separator, recycle compressor and product stripper. B is an inert that enters
with one feed; F is a by-product. Reactions, all irreversible and exothermic, in the gas phase over a non-volatile
catalyst: A + C + D -> G; A + C + E -> H; A + E -> F; 3D -> 2F. Reaction rates rise steeply with temperature.

## Flow path
- **Fresh feeds.** A (stream 1, A feed valve XMV(3)), D (stream 2, D feed valve XMV(1)) and E (stream 3, E feed valve
  XMV(2)) join the reactor feed header (stream 6). The A and C feed (stream 4, mostly A and C with a little B, through
  the A and C feed valve XMV(4)) enters the bottom of the product stripper; it strips unreacted gases out of the liquid
  product and leaves the stripper overhead (stream 5) to the reactor feed header.
- **Reactor.** The header feed (stream 6, also carrying the recycle) enters the reactor. Heat of reaction is removed by
  cooling water through internal coils; the reactor cooling water valve XMV(10) sits on the cooling water return line,
  with the outlet temperature indicator before it. The reactor product leaves as vapour (stream 7).
- **Condenser and separator.** Stream 7 is cooled in the condenser (condenser cooling water valve XMV(11) on the
  return line, outlet temperature indicator before it) and flows to the vapour-liquid separator.
- **Vapour loop.** Separator vapour passes the purge take-off (purge valve XMV(6), stream 9, removes inerts and
  by-product) to the recycle compressor. Compressor discharge returns to the reactor feed header as the recycle
  (stream 8); part can spill back to the compressor suction through the compressor recycle valve XMV(5).
- **Liquid path.** Separator liquid (stream 10, separator liquid valve XMV(7)) goes to the stripper. Stripper steam
  enters through the stripper steam valve XMV(9). Stripper bottoms are the product (stream 11, stripper liquid product
  valve XMV(8)).

## Control loops
Flow loops: D feed flow -> XMV(1); E feed flow -> XMV(2); A feed flow -> XMV(3); A and C feed flow -> XMV(4); recycle
flow -> XMV(5); purge rate -> XMV(6); stripper steam flow -> XMV(9).
Level loops: separator level -> XMV(7); stripper level -> XMV(8); reactor level -> A and C feed flow setpoint.
Temperature loops: reactor temperature -> reactor cooling water outlet temperature setpoint -> XMV(10) (cascade);
stripper temperature -> steam flow setpoint (cascade).
Composition loops (analyzer based, slow): reactor feed A -> A feed flow setpoint; reactor feed D -> D feed flow
setpoint; reactor feed E -> E feed flow setpoint; purge gas B -> purge rate setpoint; product E -> stripper temperature
setpoint.
Production rate: stripper underflow -> XMV(11).
Pressure override: separator pressure at or above 2950 kPa opens the purge valve fully; at or below 2300 kPa closes it.

## Shutdown (trip) limits
The plant trips (all feeds stop) on: reactor pressure above 3000 kPa; reactor liquid volume below 2 m3 or above 24 m3;
reactor temperature above 175 degC; separator liquid volume below 1 m3 or above 12 m3; stripper liquid volume below
1 m3 or above 8 m3. The level trips lie outside the 0-100 % indicated span of the level transmitters.

## Signals
Normal is the typical steady value at the base operating point. Analyzers: reactor feed and purge gas are sampled
every 6 min with a 6 min dead time; product every 15 min with a 15 min dead time. Valve positions are % open.

| Tag | Name | Unit | Normal |
|---|---|---|---|
| XMEAS(1) | A feed flow | kscmh | 0.25 |
| XMEAS(2) | D feed flow | kg/h | 3664 |
| XMEAS(3) | E feed flow | kg/h | 4509 |
| XMEAS(4) | A and C feed flow | kscmh | 9.35 |
| XMEAS(5) | Recycle flow | kscmh | 26.9 |
| XMEAS(6) | Reactor feed rate | kscmh | 42.3 |
| XMEAS(7) | Reactor pressure | kPa gauge | 2705 |
| XMEAS(8) | Reactor level | % | 75 |
| XMEAS(9) | Reactor temperature | degC | 120.4 |
| XMEAS(10) | Purge rate | kscmh | 0.337 |
| XMEAS(11) | Separator temperature | degC | 80.1 |
| XMEAS(12) | Separator level | % | 50 |
| XMEAS(13) | Separator pressure | kPa gauge | 2634 |
| XMEAS(14) | Separator underflow | m3/h | 25.2 |
| XMEAS(15) | Stripper level | % | 50 |
| XMEAS(16) | Stripper pressure | kPa gauge | 3102 |
| XMEAS(17) | Stripper underflow | m3/h | 22.9 |
| XMEAS(18) | Stripper temperature | degC | 65.8 |
| XMEAS(19) | Stripper steam flow | kg/h | 232 |
| XMEAS(20) | Compressor work | kW | 341 |
| XMEAS(21) | Reactor cooling water outlet temperature | degC | 94.6 |
| XMEAS(22) | Condenser cooling water outlet temperature | degC | 77.3 |
| XMEAS(23) | Reactor feed analysis A | mol % | 32.2 |
| XMEAS(24) | Reactor feed analysis B | mol % | 8.89 |
| XMEAS(25) | Reactor feed analysis C | mol % | 26.4 |
| XMEAS(26) | Reactor feed analysis D | mol % | 6.88 |
| XMEAS(27) | Reactor feed analysis E | mol % | 18.8 |
| XMEAS(28) | Reactor feed analysis F | mol % | 1.66 |
| XMEAS(29) | Purge gas analysis A | mol % | 33.0 |
| XMEAS(30) | Purge gas analysis B | mol % | 13.8 |
| XMEAS(31) | Purge gas analysis C | mol % | 24.0 |
| XMEAS(32) | Purge gas analysis D | mol % | 1.26 |
| XMEAS(33) | Purge gas analysis E | mol % | 18.6 |
| XMEAS(34) | Purge gas analysis F | mol % | 2.26 |
| XMEAS(35) | Purge gas analysis G | mol % | 4.84 |
| XMEAS(36) | Purge gas analysis H | mol % | 2.30 |
| XMEAS(37) | Product analysis D | mol % | 0.018 |
| XMEAS(38) | Product analysis E | mol % | 0.836 |
| XMEAS(39) | Product analysis F | mol % | 0.099 |
| XMEAS(40) | Product analysis G | mol % | 53.7 |
| XMEAS(41) | Product analysis H | mol % | 43.8 |
| XMV(1) | D feed valve | % | 63.0 |
| XMV(2) | E feed valve | % | 54.0 |
| XMV(3) | A feed valve | % | 24.6 |
| XMV(4) | A and C feed valve | % | 61.3 |
| XMV(5) | Compressor recycle valve | % | 22.2 |
| XMV(6) | Purge valve | % | 40.1 |
| XMV(7) | Separator liquid valve | % | 38.1 |
| XMV(8) | Stripper liquid product valve | % | 46.5 |
| XMV(9) | Stripper steam valve | % | 48.0 |
| XMV(10) | Reactor cooling water valve | % | 41.1 |
| XMV(11) | Condenser cooling water valve | % | 18.1 |
