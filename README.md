# Node Variable

Version 0.3.6. Lists the notification substitution variables for the nodes on your eisy so each one can be copied into a notification, like the old PG3x Nodes tab did.

## Use

1. Turn on **Allow API Access** for this plugin (Configuration page) and restart it. The **Variable Viewer** node's **Connection** line should read Connected.
2. On the **Variable Viewer** node run **Node** and pick from the dropdown: None (clear), System variables, User variables, Everything, a whole plugin (for example `All n001 nodes`) or one node by name. **Reload From eisy** refreshes the list of nodes.
3. The node shows ten variables per page as pairs of lines: a numbered *Description* line (for example `11 of 17: Front Door Sensor: Name of the node`) and a *Variable* line (for example `${sys.node.n001_front_door.name}`). **Next Page** / **Previous Page** move through the list.
4. Copy the variable you want from its *Variable* line and paste it into your notification (see **Copying variables** below).
5. **Search** is a dropdown too. It keeps only the variables you pick: names, addresses, raw values, or any property name in the current list. **Clear Search** shows the whole list again. Raw values are only listed when Detail Level is set to Plus raw values.
6. **Detail Level** has two choices. **Basic** lists the name, the address and each property of the node. **Plus raw values** lists the same variables and also, for each property, a second variable ending in `.raw` that gives the raw value instead of the formatted one.
7. **Export To File** writes the whole list to `notify_vars.txt` in the plugin's `files` folder (overwritten each time). The **Last Export** line shows the time of the export. The file ends with a *Triggering node forms* section: the same names and properties with a number sign in place of the node address (`${sys.node.#.name}`), which means the node that ran the program. It has one line per distinct name or property, because these forms do not depend on the address. They are only in the file, not on the node page.
8. To download the exported file, open the plugin's **Files** tab, right-click `notify_vars.txt` and choose **Download**. The Files tab has no download button. It shows when **Allow File Manager** is on for the plugin (eisy-ui 1.4.13 and later).
9. Optional text input: the Configuration page has `find` (a node, `n001_*`, `system`, `variables`, `all`) and `search` (any text). They always show what the viewer currently shows, and changing or clearing one and saving applies it to the viewer.

## Copying variables

Each variable on the Variable Viewer page is ordinary text, so you can copy it the usual way on your computer:

- Highlight the *Variable* line with the mouse, then press **Ctrl+C** (**Cmd+C** on a Mac); or
- Right-click the *Variable* line and choose **Copy**.

Then paste it into your notification with **Ctrl+V** (**Cmd+V** on a Mac), or with a right-click and **Paste**. Copy the whole variable, including the `${` at the start and the `}` at the end. You can also download the exported file (step 8) and copy variables from it in any text editor.

## What is listed

- For every node: its name (`.name`), its address (`.addr`) and each property its node type supports. A property the node has reported a value for, but its node type does not list, is included too. At Detail Level Plus, each property is also listed in a raw-value form ending in `.raw`.
- System: `${sys.date}`, `time`, `time12`, `time24`, `sunrise`, `sunrise12`, `sunrise24`, `sunset`, `sunset12`, `sunset24`.
- User variables: `${var.1.<id>}` (integer) and `${var.2.<id>}` (state).
- Format tags `:url` and `:std` may be added at the very end of any variable.

Syntax is from the Universal Devices wiki page "EMail and Networking Substitution Variables" (written for the ISY-994i). Nodes from plugins use their full address in the variable, for example `${sys.node.n001_front_door.ST}`.

## Known limits

- eisy-ui shows a text-entry command parameter as a 0-255 number picker, so Node, Search and Detail Level are dropdowns whose entries are rebuilt from the live eisy; free text goes through the Configuration page.
- The eisy core puts a backslash in front of a number sign or equals sign in text it stores. That is why the number sign forms are in the export file only (written directly, so exact), and why the note line spells out "the number sign". Quotes and ampersands are removed from the page text, and equals signs are shown as a dash.
- The two note lines are written onto the node each time the plugin starts or reloads (first set to 0, then to 1 with the text), because the core keeps old display text when the value does not change.
- The Files tab needs **Allow File Manager** (`fileManager`) in the plugin's registration. The plugin only logs changes made to files in that folder; it never alters your files.
- Variable values and the list of properties each node type supports are read from the eisy. If either read fails, the problem is logged and the list is built from what is available, so it may be shorter than expected.
- Variables not documented on the wiki (for example alert variables) are not listed.
- Names longer than 200 characters are shortened on the page (not in the file).

## Tests

`python3 -m pytest tests/` from the plugin folder (needs `udi_interface`).

## Acknowledgements

Developed with eisy-ai.
