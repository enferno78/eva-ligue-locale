# Politique de sécurité

EVA Ligue Locale est un outil non officiel, développé de façon indépendante. Il n'est ni affilié à EVA France ni à Liquipedia.

## Signaler une faille

Merci de ne **pas** ouvrir une issue publique pour une faille de sécurité.
Utilise plutôt la fonction « Report a vulnerability » (signalement privé) de l'onglet **Security** de ce dépôt GitHub.
Si elle n'est pas disponible, contacte le mainteneur par message privé sur GitHub (compte : enferno78).

Indique dans ton message :
- la version concernée (affichée dans Aide > À propos) ;
- les étapes pour reproduire le problème ;
- l'impact que tu imagines.

Je réponds dès que possible et je corrige la faille dans une nouvelle version avant toute publication détaillée.

## Versions prises en charge

Seule la dernière version publiée (Release) reçoit les corrections de sécurité.

## Vérifier l'intégrité du programme

Les versions officielles sont publiées uniquement dans la section **Releases** de ce dépôt.
Chaque Release indique l'empreinte SHA-256 du zip. Pour vérifier un fichier sous Windows :

    Get-FileHash '.\EVA Ligue Locale 2.7.zip'

Si l'empreinte ne correspond pas à celle de la Release, n'utilise pas le fichier.
