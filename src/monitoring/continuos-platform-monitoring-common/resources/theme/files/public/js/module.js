/*
 * Business Process titles "<type><U+2028><name>" (continuos-platform-monitoring-app,
 * 99_locals.tf): the file of the Business Process has one line per node, so the
 * line break is U+2028, shown by the browser as a space. Here it becomes a <br>,
 * inside a span: the tile title is a flex container, a bare <br> would be ignored.
 * The first part (the type) gets its own span, styled by the theme (default.less).
 * Run on every rendered container (first load, navigation, auto-refresh)
 */
(function ($) {
    'use strict';

    var LS = '\u2028';

    function breakTitles(root) {
        var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
            acceptNode: function (node) {
                return node.nodeValue.indexOf(LS) === -1 ? NodeFilter.FILTER_SKIP : NodeFilter.FILTER_ACCEPT;
            }
        });

        var nodes = [];
        while (walker.nextNode()) {
            nodes.push(walker.currentNode);
        }

        nodes.forEach(function (node) {
            // no markup inside form controls and scripts: a space there
            if ($(node.parentNode).is('option, textarea, script, style')) {
                node.nodeValue = node.nodeValue.split(LS).join(' ');
                return;
            }

            var span = document.createElement('span');
            span.className = 'pagopa-title';
            node.nodeValue.split(LS).forEach(function (part, i) {
                if (i === 0) {
                    var type = document.createElement('span');
                    type.className = 'pagopa-title-type';
                    type.textContent = part;
                    span.appendChild(type);
                    return;
                }
                span.appendChild(document.createElement('br'));
                span.appendChild(document.createTextNode(part));
            });
            node.parentNode.replaceChild(span, node);
        });
    }

    // grid of the first level (domains): every tile links to a node
    // (...&node=<domain>) and has no two-line title (hosts and AKS namespaces have
    // it, from the second level on); the leaves (checks) link to Icinga DB
    function markTopTiles(root) {
        $(root).find('.tiles').addBack('.tiles').each(function () {
            var tiles = $(this).children('div');
            var top = tiles.length > 0 && tiles.toArray().every(function (tile) {
                var link = $(tile).children('a').first();
                return link.length > 0
                    && /[?&]node=/.test(link.attr('href') || '')
                    && link.find('.pagopa-title').length === 0;
            });
            $(this).toggleClass('pagopa-top-tiles', top);
        });
    }

    /*
     * Tooltip of the first level tiles not OK: the nodes of the second level
     * (hosts, AKS namespaces, synthetic) not OK and, under each, its checks not
     * OK. Read from the tree view of the node (the tile link with mode=tree,
     * TreeRenderer of the businessprocess module): same states as the BP, acks
     * and downtimes included. Loaded on hover only, cached for CACHE_MS per tile
     * link and state. If the markup changes, the tooltip says so and the tile
     * stays as it is
     */
    var PROBLEMS = ['critical', 'down', 'warning', 'unknown', 'unreachable', 'missing'];
    var STATES = PROBLEMS.concat(['ok', 'up', 'pending', 'empty']);
    var CACHE_MS = 30000;
    var MAX_NODES = 8;
    var MAX_CHECKS = 5;
    var cache = {};
    var tooltip = null;
    var current = null;

    function problemOf(classes) {
        var list = (classes || '').split(/\s+/);
        for (var i = 0; i < PROBLEMS.length; i++) {
            if (list.indexOf(PROBLEMS[i]) !== -1) {
                return PROBLEMS[i];
            }
        }
        return null;
    }

    // state of a tree item: classes of the li for BP nodes, state ball for the
    // monitored nodes (the state of the child as seen by the parent)
    function itemState(li) {
        if ($(li).hasClass('bp')) {
            return problemOf(li.className);
        }
        var ball = $(li).children('.state-ball').first().attr('class') || '';
        var m = ball.match(new RegExp('\\bstate-(' + STATES.join('|') + ')\\b'));
        return m && PROBLEMS.indexOf(m[1]) !== -1 ? m[1] : null;
    }

    // name of a tree item: alias of the BP nodes, "<host>;<service>" of the
    // monitored ones shown as the service (the host is the parent node)
    function itemName(li) {
        var $li = $(li);
        if ($li.hasClass('bp')) {
            var alias = $li.children('details').children('summary').children('span:not([class])').first().text();
            return (alias || $li.attr('data-node-name') || '').split(LS).join(': ');
        }
        var name = $li.attr('data-node-name') || $li.children('a').first().text();
        var sep = name.indexOf(';');
        if (sep === -1) {
            return name;
        }
        var service = name.substr(sep + 1);
        return service === 'Hoststatus' ? 'Host ' + name.substr(0, sep) : service;
    }

    function handled(li) {
        return $(li).hasClass('handled') || $(li).children('.state-ball').hasClass('handled');
    }

    function parseTree(html) {
        var doc = new DOMParser().parseFromString(html, 'text/html');
        var root = doc.querySelector('ul.bp[data-node-name]');
        if (!root) {
            return null;
        }
        return $(root).children('li.bp').toArray().map(function (li) {
            var state = itemState(li);
            if (!state) {
                return null;
            }
            var checks = $(li).children('details').children('ul').children('li').toArray()
                .map(function (child) {
                    var s = itemState(child);
                    return s ? { name: itemName(child), state: s, handled: handled(child) } : null;
                })
                .filter(Boolean);
            return { name: itemName(li), state: state, handled: handled(li), checks: checks };
        }).filter(Boolean);
    }

    function stateLine(item, cls) {
        var line = $('<div>').addClass(cls).addClass('pagopa-tip-' + item.state);
        $('<span class="pagopa-tip-dot">').appendTo(line);
        $('<span class="pagopa-tip-name">').text(item.name).appendTo(line);
        if (item.handled) {
            $('<span class="pagopa-tip-handled">').text('gestito').appendTo(line);
        }
        return line;
    }

    function more(n) {
        return $('<div class="pagopa-tip-more">').text('+' + n + ' altri');
    }

    function content(nodes) {
        var box = $('<div>');
        if (nodes === null) {
            return box.text('Dettaglio non disponibile');
        }
        if (nodes.length === 0) {
            return box.text('Nessun nodo in errore');
        }
        nodes.slice(0, MAX_NODES).forEach(function (node) {
            box.append(stateLine(node, 'pagopa-tip-node'));
            node.checks.slice(0, MAX_CHECKS).forEach(function (check) {
                box.append(stateLine(check, 'pagopa-tip-check'));
            });
            if (node.checks.length > MAX_CHECKS) {
                box.append(more(node.checks.length - MAX_CHECKS).addClass('pagopa-tip-check'));
            }
        });
        if (nodes.length > MAX_NODES) {
            box.append(more(nodes.length - MAX_NODES));
        }
        return box;
    }

    // appended to the body: the tiles clip what overflows (overflow: hidden)
    function showTooltip(tile, box) {
        if (!tooltip) {
            tooltip = $('<div id="pagopa-bp-tooltip" role="tooltip">').appendTo(document.body);
        }
        tooltip.empty().append(box).show();

        var rect = tile.getBoundingClientRect();
        var w = tooltip.outerWidth();
        var h = tooltip.outerHeight();
        var left = Math.max(8, Math.min(rect.left, window.innerWidth - w - 8));
        var top = rect.bottom + 8;
        if (top + h > window.innerHeight - 8 && rect.top - h - 8 >= 8) {
            top = rect.top - h - 8;
        }
        tooltip.css({ left: left + 'px', top: top + 'px' });
    }

    // the link of the tile (keyboard focus) is described by the tooltip
    function hideTooltip() {
        if (current) {
            $(current).children('a').first().removeAttr('aria-describedby');
        }
        current = null;
        if (tooltip) {
            tooltip.hide();
        }
    }

    function openTooltip(tile) {
        var state = problemOf(tile.className);
        var href = $(tile).children('a').first().attr('href');
        if (!state || !href) {
            return;
        }
        current = tile;
        $(tile).children('a').first().attr('aria-describedby', 'pagopa-bp-tooltip');

        var url = new URL(href, window.location.href);
        url.searchParams.set('mode', 'tree');
        var key = url.toString() + '|' + tile.className;
        var hit = cache[key];
        if (hit && Date.now() - hit.time < CACHE_MS) {
            showTooltip(tile, content(hit.nodes));
            return;
        }

        showTooltip(tile, $('<div>').text('Caricamento…'));
        $.ajax({ url: url.toString(), dataType: 'html' })
            .done(function (html) {
                cache[key] = { time: Date.now(), nodes: parseTree(html) };
            })
            .fail(function () {
                cache[key] = { time: Date.now(), nodes: null };
            })
            .always(function () {
                if (current === tile) {
                    showTooltip(tile, content(cache[key].nodes));
                }
            });
    }

    // mouse on the tile, keyboard focus on its link; Escape closes it
    $(document).on('mouseenter', '.pagopa-top-tiles > div', function () {
        openTooltip(this);
    });
    $(document).on('mouseleave', '.pagopa-top-tiles > div', hideTooltip);
    $(document).on('focusin', '.pagopa-top-tiles > div > a', function () {
        openTooltip(this.parentNode);
    });
    $(document).on('focusout', '.pagopa-top-tiles > div > a', hideTooltip);
    $(document).on('keydown', function (e) {
        if (e.key === 'Escape' && current) {
            hideTooltip();
        }
    });

    function render(root) {
        breakTitles(root);
        markTopTiles(root);
    }

    $(document).on('rendered', function (e) {
        // the auto-refresh replaces the tiles: no mouseleave for the old one
        if (current && !document.body.contains(current)) {
            hideTooltip();
        }
        render(e.target);
    });

    $(function () {
        render(document.body);
    });
}(jQuery));
