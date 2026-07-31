# Exécutable Windows

`startStencil.exe` contient Python, Flask, Shapely, les templates et les ressources statiques du GUI.

Au lancement, il choisit un port local disponible et ouvre automatiquement le navigateur. Les fichiers de travail sont enregistrés dans `%LOCALAPPDATA%\ecStencil\workspace`.

Pour reconstruire l'exécutable depuis les sources, lancer `buildExe.bat`. Le script utilise l'environnement `.venv` du projet et installe PyInstaller si nécessaire.
