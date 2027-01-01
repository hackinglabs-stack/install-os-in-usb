# Portable-run window: prototype with a simulated engine

`src/install_os_in_usb/gui/launcher.py` is the window of the portable run
("Start my system", #78). Nothing in the program opens it yet and no engine
ships with it. The session engine is draft #80.

`screenshots.py` renders every state with a **simulated** engine that only
returns sample values; the window shows a "Prototype with a simulated engine"
banner. Nothing is started, saved or deleted.

```sh
QT_QPA_PLATFORM=offscreen python experiments/launcher-prototype/screenshots.py out --language en
QT_QPA_PLATFORM=offscreen python experiments/launcher-prototype/screenshots.py out --language it --scale 2 --width 420
```

The states have the same values as `portable.session.State` in #80:
`running`, `deciding`, `interrupted`, `saving`, `staged` (a new image was
prepared and verified, not active) and `discarded`.

While a copy is prepared, the window also shows the step the engine reports
(`preparing`, `copying`, `verifying`, `syncing`, the values of
`portable.session.StagePhase` in #80). The screenshots include one sample step.
