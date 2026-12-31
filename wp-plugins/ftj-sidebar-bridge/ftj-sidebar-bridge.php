<?php
/**
 * Plugin Name: FTJ Sidebar Bridge
 * Description: Adds a "Sidebar content" block. Whatever is placed inside it is not shown where the block sits in the page; it is printed in the theme's right-hand Page Sidebar instead, at the top (above the global sidebar boxes), the bottom (below them) or very last. Used by the FTJ site migration for the Roobrik survey, page buttons, Additional Resources and the award badge.
 * Version:     1.0.0
 * Author:      FTJ site migration
 */

if ( ! defined( 'ABSPATH' ) ) { exit; }

/** Sidebar rows collected while the page content renders (the content renders before the sidebar). */
global $ftj_sidebar_rows;
$ftj_sidebar_rows = array();

add_action( 'init', function () {
	wp_register_script(
		'ftj-sidebar-bridge-editor',
		plugins_url( 'editor.js', __FILE__ ),
		array( 'wp-blocks', 'wp-element', 'wp-block-editor', 'wp-components' ),
		'1.0.0',
		true
	);
	register_block_type( 'ftj/sidebar-content', array(
		'attributes'      => array(
			// top = above the theme's global sidebar boxes; bottom = below them; last = very last thing in the sidebar;
			// below = NOT in the sidebar: full width under the content + sidebar (used for the photo album)
			'position' => array( 'type' => 'string', 'default' => 'top' ),
		),
		'editor_script'   => 'ftj-sidebar-bridge-editor',
		'render_callback' => 'ftj_sidebar_bridge_render',
	) );
} );

/** Block render: keep the inner HTML for the sidebar and print nothing here. */
function ftj_sidebar_bridge_render( $attributes, $content ) {
	global $ftj_sidebar_rows;
	if ( ! is_admin() && ! is_feed() && trim( $content ) !== '' ) {
		$pos = isset( $attributes['position'] ) ? $attributes['position'] : 'top';
		if ( ! in_array( $pos, array( 'top', 'bottom', 'last', 'below' ), true ) ) { $pos = 'top'; }
		$ftj_sidebar_rows[] = array( 'pos' => $pos, 'html' => $content );
	}
	return '';
}

/** Print the collected rows for one position. */
function ftj_sidebar_bridge_print( $positions ) {
	global $ftj_sidebar_rows;
	foreach ( $positions as $pos ) {
		foreach ( $ftj_sidebar_rows as $k => $row ) {
			if ( $row['pos'] === $pos ) {
				echo '<div class="widget widget_page_sidebar widget_block ftj-sidebar-bridge" style="margin-bottom:30px">' . $row['html'] . '</div>';
				unset( $ftj_sidebar_rows[ $k ] );
			}
		}
	}
}

/** Rows marked top go before the theme's global Page Sidebar boxes; bottom, then last, go after them. */
add_action( 'dynamic_sidebar_before', function ( $index ) {
	if ( 'page-sidebar' === $index ) { ftj_sidebar_bridge_print( array( 'top' ) ); }
} );
add_action( 'dynamic_sidebar_after', function ( $index ) {
	if ( 'page-sidebar' === $index ) { ftj_sidebar_bridge_print( array( 'bottom', 'last' ) ); }
} );

/** Rows marked below: full width, under the content + sidebar row, just before the footer. */
add_action( 'get_footer', function () {
	global $ftj_sidebar_rows;
	$html = '';
	foreach ( (array) $ftj_sidebar_rows as $k => $row ) {
		if ( 'below' === $row['pos'] ) { $html .= $row['html']; unset( $ftj_sidebar_rows[ $k ] ); }
	}
	if ( '' === $html ) { return; }
	echo '<style>
.ftj-below .content-info-wrap{display:block;padding:0 0 60px}
.ftj-below .wp-block-gallery{display:grid !important;grid-template-columns:repeat(3,1fr);gap:16px;margin:0;padding:0}
.ftj-below .wp-block-gallery figure.wp-block-image{margin:0 !important;width:100% !important;max-width:none !important;flex:none}
.ftj-below .wp-block-gallery figure.wp-block-image a{display:block}
.ftj-below .wp-block-gallery figure.wp-block-image img{display:block;width:100% !important;max-width:none;height:240px;object-fit:cover;border-radius:6px}
@media(max-width:900px){.ftj-below .wp-block-gallery{grid-template-columns:repeat(2,1fr)}}
@media(max-width:560px){.ftj-below .wp-block-gallery{grid-template-columns:1fr}}
</style>';
	// Same wrappers as the theme's page template (content-info-wrap = 90% wide, max 1400px, centred) so the album
	// spans exactly from the left edge of the content column to the right edge of the sidebar.
	echo '<section class="content-blocks int ftj-below"><div class="content wrap"><div class="content-info-wrap">' . $html . '</div></div></section>';
} );

/**
 * Page flow, measured in the browser (desktop layout only):
 *  1. Under a short sidebar: content that would start below the bottom of the sidebar moves into a full-width block
 *     under the content + sidebar row (before the photo album), so there is no empty column.
 *  2. Wherever the page has no sidebar beside the text (that full-width block, or a page without a sidebar), a lone
 *     image stacked directly above or below a text section is put side by side with it: text then image = image on
 *     the right; image then text = image on the left. Stacks again on small screens.
 * Turn off with   add_filter( 'ftj_sidebar_bridge_flow_below', '__return_false' );   (1)
 *                 add_filter( 'ftj_sidebar_bridge_side_by_side', '__return_false' );  (2)
 */
add_action( 'wp_footer', function () {
	if ( ! is_singular() || is_home() || is_archive() ) { return; }
	$flow = apply_filters( 'ftj_sidebar_bridge_flow_below', true ) ? 1 : 0;
	$sbs  = apply_filters( 'ftj_sidebar_bridge_side_by_side', true ) ? 1 : 0;
	if ( ! $flow && ! $sbs ) { return; }
	?>
<style>
.page .content-info-wrap>aside,.single .content-info-wrap>aside{box-sizing:border-box;background:#efecdb;border-radius:20px;padding:26px 24px 24px}
.single .content-info-wrap>aside .widget-title,.single .content-info-wrap>aside h2,.single .content-info-wrap>aside h3{font-size:1.5rem}
.single .entry.news>figure.img{display:none}
.ftj-price-box{background:#f9f7ea;border:1px solid #d9d4b0;border-radius:12px;padding:20px 24px;margin:0 0 20px}.ftj-price-box>*:last-child{margin-bottom:0}
.ftj-price-table td,.ftj-price-table th,.wp-block-media-text__content table td,.wp-block-media-text__content table th{padding:.3em 1.4em .3em 0;border:0;vertical-align:top}
.ftj-price-table td:first-child,.ftj-price-table th:first-child{white-space:nowrap}
.ftj-price-table table{width:auto;max-width:100%}
.ftj-price-media .wp-block-media-text__content{padding:0 0 0 32px}
.ftj-price-cols{gap:40px}
.page .content-info-wrap>aside>*:last-child,.page .content-info-wrap>aside .ftj-sidebar-bridge:last-child{margin-bottom:0 !important}
.page .content-info-wrap>aside figure.wp-block-image{display:flex;justify-content:center;margin:0 auto;text-align:center}
.page .content-info-wrap>aside figure.wp-block-image img{margin:0 auto}
.page .content-info-wrap>aside .has-light-tan-background-color{background-color:#e4dfc2 !important}
.ftj-sbs{display:flex;gap:40px;align-items:center;margin:0 0 1.5em}
.ftj-sbs>.ftj-sbs-text{flex:1 1 0;min-width:0}
.ftj-sbs>figure.wp-block-image{flex:0 0 38%;max-width:38%;margin:0;display:flex;align-items:center;justify-content:center}
.ftj-sbs>figure.wp-block-image img{display:block;width:auto;max-width:100%;height:auto}
.ftj-cards-page .ftj-sbs>figure.wp-block-image img{width:100%;max-height:340px;object-fit:cover;object-position:center top}
.content-info-wrap>.content-info>figure.wp-block-image{display:flex;justify-content:center;margin-left:auto;margin-right:auto}
.content-info-wrap>.content-info>figure.wp-block-image img{width:auto;max-width:100%;height:auto}
.content-info-wrap>.content-info>figure.wp-block-image,#ftj-flow-tail>figure.wp-block-image{margin-bottom:1.5em}
.page .wp-block-columns:has(>.wp-block-column>figure.wp-block-image:first-child)>.wp-block-column>figure.wp-block-image{margin:0 0 .6em;width:auto}   /* cards (staff, people): one picture size */
.page .wp-block-columns:has(>.wp-block-column>figure.wp-block-image:first-child)>.wp-block-column>figure.wp-block-image img{width:140px !important;height:175px !important;max-width:100%;object-fit:cover;object-position:center top;border-radius:4px}   /* same space under a picture as between paragraphs */
.ftj-cards{display:grid;grid-template-columns:1fr 1fr;gap:32px 40px;margin:0 0 1.5em;align-items:start}
.ftj-cards>.ftj-card>:first-child{display:flex;align-items:flex-end;min-height:2.6em;line-height:1.3;margin-top:0}   /* one- and two-line titles: pictures still line up */
.ftj-card>figure.wp-block-image{margin:0 0 .8em}
.ftj-card>figure.wp-block-image img{display:block;width:100%;max-width:100%;height:auto;aspect-ratio:3/2;object-fit:cover}
@media(max-width:700px){.ftj-cards{grid-template-columns:1fr}}
figure.wp-block-image.ftj-img-65 img{max-width:65% !important;height:auto !important}
/* half size: floated, so the heading and text move up beside it instead of waiting below the sidebar */
.content-info-wrap>.content-info>figure.wp-block-image.ftj-img-50,#ftj-flow-tail>figure.wp-block-image.ftj-img-50{display:block;float:left;width:240px;max-width:40%;margin:.35em 1.8em 1em 0}
figure.wp-block-image.ftj-img-50 img{width:100% !important;max-width:100% !important;height:auto !important}
figure.wp-block-image.ftj-img-full img{width:100% !important;max-width:100% !important;height:auto !important}
.ftj-sbs>figure.wp-block-image.ftj-img-full{flex-basis:100%;max-width:100%}
@media(max-width:900px){.ftj-sbs{display:block}.ftj-sbs>figure.wp-block-image{max-width:100%}}
/* Page review 2026-12-22: branded section headings (the H1 stays black), even space around a picture that opens the
   page, intro media-text, sidebar related links, and the Gravity Form placeholder */
.content-info h2:not(.has-text-color),.content-info h3:not(.has-text-color),.content-info h4:not(.has-text-color),
#ftj-flow-tail h2:not(.has-text-color),#ftj-flow-tail h3:not(.has-text-color),#ftj-flow-tail h4:not(.has-text-color),
.ftj-below h2:not(.has-text-color),.ftj-below h3:not(.has-text-color),
.ftj-sidebar-bridge h2:not(.has-text-color),.ftj-sidebar-bridge h3:not(.has-text-color),.ftj-sidebar-bridge h4:not(.has-text-color){color:#105c64}
.page .content-info-wrap{padding-top:48px}
.content-info-wrap>.content-info>figure.wp-block-image:first-child{margin-bottom:48px}
.ftj-intro-media{gap:32px;margin:0 0 1.5em}
.content-info-wrap>.content-info>figure.wp-block-image.ftj-intro-float{display:block;float:right;width:34%;max-width:34%;margin:.35em 0 1em 1.8em}
.content-info-wrap>.content-info>figure.wp-block-image.ftj-intro-float img{display:block;width:100%;max-width:100%;height:auto;border-radius:12px}
@media(max-width:700px){.content-info-wrap>.content-info>figure.wp-block-image.ftj-intro-float{float:none;width:100%;max-width:100%;margin:0 0 1em}}
.ftj-intro-media .wp-block-media-text__content{padding:0 !important}
.ftj-intro-media .wp-block-media-text__media img{width:100%;height:auto;object-fit:cover}
.ftj-sidebar-bridge .wp-block-buttons.ftj-sidebar-links{flex-direction:column;align-items:stretch;gap:8px}
.ftj-sidebar-bridge .ftj-sidebar-links .wp-block-button,.ftj-sidebar-bridge .ftj-sidebar-links .wp-block-button__link{width:100%;text-align:center;box-sizing:border-box}
.ftj-form-placeholder{display:flex;align-items:center;justify-content:center;min-height:260px;border:2px dashed #b4ab7d;border-radius:12px;background:#f9f7ea;text-align:center;margin:1.5em 0}
.ftj-form-placeholder p{margin:0;font-weight:600;color:#6b6340}
#ftj-flow-tail{display:flow-root}   /* a floated map or picture stays inside, never beside the footer */
.ftj-map-placeholder{float:right;width:40%;min-height:300px;margin:0 0 1em 1.5em;clear:right}
@media(max-width:900px){.ftj-map-placeholder{float:none;width:auto;margin:1.5em 0}}
</style>
<script>
( function () {
	var CARDS = <?php echo in_array( get_page_uri( get_queried_object_id() ), (array) apply_filters( 'ftj_sidebar_bridge_card_pages', array( 'give-volunteer/ways-to-give' ) ), true ) ? 1 : 0; /* photo cards: only these pages */ ?>;
	var TURNS = <?php echo in_array( get_page_uri( get_queried_object_id() ), array( 'about-us/our-team/board' ), true ) ? 1 : 0; /* text then picture, picture then text */ ?>;
	var IMG = <?php echo wp_json_encode( ftj_sidebar_bridge_first_image_class() ); ?>;   // size asked for on this page's first picture
	var FLOW = <?php echo (int) $flow; ?>, SBS = <?php echo (int) $sbs; ?>;
	var moved = [], split = null, widened = null, pairs = 0;   // split = { orig, clone }: a list continued full width below the sidebar
	function isText( n ) { return /^(P|UL|OL|H[1-6])$/.test( n.tagName ) || n.classList.contains( 'wp-block-buttons' ); }
	function isHead( n ) { return /^H[1-6]$/.test( n.tagName ); }
	function isImg( n ) { return n.tagName === 'FIGURE' && n.classList.contains( 'wp-block-image' ) && ! /\b(align(left|right)|ftj-img-50)\b/.test( n.className ); }
	function hasBody( run ) { return run.some( function ( n ) { return ! isHead( n ); } ); }

	function undoSbs() {
		Array.prototype.slice.call( document.querySelectorAll( '.ftj-sbs' ) ).forEach( function ( w ) {
			var parent = w.parentNode;
			Array.prototype.slice.call( w.children ).forEach( function ( c ) {
				if ( c.classList.contains( 'ftj-sbs-text' ) ) {
					Array.prototype.slice.call( c.children ).forEach( function ( t ) { parent.insertBefore( t, w ); } );
				} else { parent.insertBefore( c, w ); }
			} );
			parent.removeChild( w );
		} );
	}

	// Two or more sections in a row that are each a heading, one picture and a little text become a grid of cards
	function undoCards() {
		Array.prototype.slice.call( document.querySelectorAll( '.ftj-cards' ) ).forEach( function ( grid ) {
			Array.prototype.slice.call( grid.children ).forEach( function ( card ) {
				while ( card.firstChild ) { grid.parentNode.insertBefore( card.firstChild, grid ); }
			} );
			grid.parentNode.removeChild( grid );
		} );
		Array.prototype.slice.call( document.querySelectorAll( '.ftj-card' ) ).forEach( function ( card ) {   // the lifted one
			while ( card.firstChild ) { card.parentNode.insertBefore( card.firstChild, card ); }
			card.parentNode.removeChild( card );
		} );
	}

	function liftFirstCard( box, aside ) {   // room beside the sidebar above the grid: the first card goes there, the rest move up
		var grid = box.querySelector( ':scope > .ftj-cards' ), before = grid && grid.previousElementSibling;
		if ( ! before || aside.getBoundingClientRect().bottom - before.getBoundingClientRect().bottom < 150 ) { return; }
		box.insertBefore( grid.firstElementChild, grid );
	}

	function cardAt( kids, i ) {   // the nodes of one card starting at i, or null
		if ( ! kids[ i ] || ! isHead( kids[ i ] ) || ! kids[ i + 1 ] || ! isImg( kids[ i + 1 ] ) ) { return null; }
		var k = i + 2, length = 0;
		while ( kids[ k ] && kids[ k ].tagName === 'P' ) { length += kids[ k ].textContent.length; k++; }
		if ( k === i + 2 || length > 350 || ( kids[ k ] && ! isHead( kids[ k ] ) ) ) { return null; }
		return kids.slice( i, k );
	}

	function cards( box ) {
		var kids = Array.prototype.slice.call( box.children ), i = 0;
		while ( i < kids.length ) {
			var found = [], at = i, one;
			while ( ( one = cardAt( kids, at ) ) && one[ 0 ].tagName === kids[ i ].tagName ) { found.push( one ); at += one.length; }
			if ( found.length < 2 ) { i++; continue; }
			var grid = document.createElement( 'div' );
			grid.className = 'ftj-cards';
			box.insertBefore( grid, found[ 0 ][ 0 ] );
			found.forEach( function ( nodes ) {
				var card = document.createElement( 'div' );
				card.className = 'ftj-card';
				nodes.forEach( function ( n ) { card.appendChild( n ); } );
				grid.appendChild( card );
			} );
			i = at;
		}
	}

	function sideBySide( box ) {
		var kids = Array.prototype.slice.call( box.children ), used = [], i, k;
		for ( i = 0; i < kids.length; i++ ) {
			var img = kids[ i ];
			if ( ! isImg( img ) || used.indexOf( img ) > -1 ) { continue; }
			var run = [], left = false;
			for ( k = i - 1; k >= 0 && isText( kids[ k ] ) && used.indexOf( kids[ k ] ) < 0; k-- ) {   // section above: up to and including its heading
				run.unshift( kids[ k ] );
				if ( isHead( kids[ k ] ) ) { break; }
			}
			if ( ! hasBody( run ) ) {                                                                    // else the section below
				run = []; left = true;
				for ( k = i + 1; k < kids.length && isText( kids[ k ] ); k++ ) {
					if ( isHead( kids[ k ] ) && run.length && hasBody( run ) ) { break; }
					run.push( kids[ k ] );
				}
				if ( ! hasBody( run ) ) { continue; }
			}
			var wrap = document.createElement( 'div' ), txt = document.createElement( 'div' );
			wrap.className = 'ftj-sbs'; txt.className = 'ftj-sbs-text';
			box.insertBefore( wrap, left ? img : run[ 0 ] );
			var right = TURNS ? pairs++ % 2 === 0 : CARDS ? pairs++ % 2 === 1 : ! left;   // chosen pages alternate left and right
			run.forEach( function ( n ) { txt.appendChild( n ); used.push( n ); } );
			if ( right ) { wrap.appendChild( txt ); wrap.appendChild( img ); } else { wrap.appendChild( img ); wrap.appendChild( txt ); }
			used.push( img );
		}
	}

	function unwiden() {
		if ( widened ) { widened.style.width = ''; widened.style.height = ''; widened = null; }
	}

	function undoSplit() {
		if ( split ) {
			while ( split.clone.firstChild ) { split.orig.appendChild( split.clone.firstChild ); }
			if ( split.clone.parentNode ) { split.clone.parentNode.removeChild( split.clone ); }
			split.orig.style.marginBottom = '';
			split = null;
		}
	}

	function run() {
		undoSbs();
		undoSplit();
		unwiden();
		var wrap = document.querySelector( '.content-info-wrap' ), boxes = [], desktop = true;
		var info = wrap && wrap.querySelector( ':scope > .content-info' ), aside = wrap && wrap.querySelector( ':scope > aside' );
		var tail = document.getElementById( 'ftj-flow-tail' );
		if ( info ) {
			moved.forEach( function ( n ) { info.appendChild( n ); } );   // put anything moved earlier back, so measuring starts from the original layout
			moved = [];
			if ( tail ) { tail.style.display = 'none'; }
			wrap.style.paddingBottom = '';
		}
		undoCards();
		var body = info || document.querySelector( '.content-blocks.full > .content' );
		var first = IMG && body && body.querySelector( 'figure.wp-block-image' );
		if ( first && ! document.querySelector( 'figure.' + IMG ) ) { first.classList.add( IMG ); }
		if ( CARDS ) { document.body.classList.add( 'ftj-cards-page' ); }
		if ( CARDS && SBS && body ) {
			cards( body );
			if ( aside && aside.children.length ) { liftFirstCard( body, aside ); }
		}                        // before the sidebar split, so a grid stays whole
		if ( wrap && info ) {
			desktop = getComputedStyle( wrap ).flexDirection === 'row' && ( ! aside || aside.getBoundingClientRect().left > info.getBoundingClientRect().left );
			if ( ! aside || ! aside.children.length ) { boxes.push( info ); }                              // page without a sidebar
			else if ( desktop && FLOW ) {
				// keep in the column every block that ends within 60px of the sidebar's bottom edge (so a short heading +
				// paragraph fills the gap beside the badge); the first block that ends lower, and all after it, go full width
				var limit = aside.getBoundingClientRect().bottom, kids = Array.prototype.slice.call( info.children ), cut = -1, i;
				for ( i = 0; i < kids.length; i++ ) {
					var pic = info.querySelector( ':scope > figure.ftj-img-50' ), pr = pic && pic.getBoundingClientRect();   // a floated picture and the text beside it stay together
					if ( pr && pr.top < limit - 120 && kids[ i ].getBoundingClientRect().top < pr.bottom - 40 ) { continue; }
					if ( kids[ i ].getBoundingClientRect().bottom > limit + 60 ) { cut = i; break; }
				}
				if ( cut > 0 && cut < kids.length - 1 && limit - kids[ cut - 1 ].getBoundingClientRect().bottom > 120 &&
					( kids[ cut ].classList.contains( 'wp-block-columns' ) || kids[ cut ].classList.contains( 'ftj-card' ) ||                                   // a row of cards cannot be split: it fills the gap beside the sidebar instead of leaving it empty
					( ! isHead( kids[ cut ] ) && kids[ cut ].getBoundingClientRect().bottom <= limit + 160 ) ) ) { cut++; }   // a block that overshoots the sidebar a little is better than a big blank gap
				var listSplit = null;
				if ( cut > 0 && /^(UL|OL)$/.test( kids[ cut ].tagName ) ) {                                   // a list that runs past the sidebar: first items stay beside it, the rest continue full width
					var lis = Array.prototype.slice.call( kids[ cut ].children ), keep = 0;
					while ( keep < lis.length && lis[ keep ].getBoundingClientRect().bottom <= limit + 20 ) { keep++; }
					if ( keep >= 2 && lis.length - keep >= 2 ) { listSplit = { el: kids[ cut ], from: keep }; cut++; }
				}
				if ( ! listSplit ) {
					while ( cut > 1 && isHead( kids[ cut - 1 ] ) ) { cut--; }                                // never strand a heading at the end of the column
				}
				if ( cut > 0 ) {
					if ( ! tail ) {
						tail = document.createElement( 'div' );
						tail.id = 'ftj-flow-tail';
						tail.className = 'content-info';
						tail.style.cssText = 'width:90%;max-width:1400px;margin:0 auto;padding-bottom:60px';
						wrap.parentNode.insertBefore( tail, wrap.nextSibling );
					}
					tail.style.display = '';
					if ( listSplit ) {
						var clone = listSplit.el.cloneNode( false ), all = Array.prototype.slice.call( listSplit.el.children );
						if ( listSplit.el.tagName === 'OL' ) { clone.setAttribute( 'start', ( parseInt( listSplit.el.getAttribute( 'start' ) || '1', 10 ) + listSplit.from ) ); }
						all.slice( listSplit.from ).forEach( function ( li ) { clone.appendChild( li ); } );
						listSplit.el.style.marginBottom = '0';
						clone.style.marginTop = '0';
						tail.appendChild( clone );
						split = { orig: listSplit.el, clone: clone };
					}
					moved = kids.slice( cut );
					moved.forEach( function ( n ) { tail.appendChild( n ); } );
					wrap.style.paddingBottom = listSplit ? '0' : '40px';
					boxes.push( tail );
					// the column beside the sidebar ends well above the sidebar's bottom edge: widen the opening picture
					// to take up the slack, instead of leaving a blank gap (never past its own pixel size or the column)
					var gap = limit - kids[ cut - 1 ].getBoundingClientRect().bottom, fig = kids[ 0 ];
					if ( gap > 70 && isImg( fig ) ) {
						var im = fig.querySelector( 'img' ), r = im && im.getBoundingClientRect();
						if ( r && r.height > 0 ) {
							var nw = Math.min( info.getBoundingClientRect().width, im.naturalWidth || r.width, r.width * ( r.height + gap - 30 ) / r.height );
							if ( nw > r.width + 20 ) { im.style.width = Math.round( nw ) + 'px'; im.style.height = 'auto'; widened = im; }
						}
					}
				}
			}
		} else {
			var full = document.querySelector( '.content-blocks.full > .content' );                          // the theme's "Full" template: no sidebar
			if ( full ) { boxes.push( full ); }
		}
		pairs = 0;
		if ( SBS && desktop ) { boxes.forEach( sideBySide ); }
	}
	var t;
	function later() { clearTimeout( t ); t = setTimeout( run, 150 ); }
	if ( document.readyState === 'loading' ) { document.addEventListener( 'DOMContentLoaded', run ); } else { run(); }
	window.addEventListener( 'load', run );
	window.addEventListener( 'resize', later );
	if ( window.ResizeObserver ) {                                   // the sidebar grows when the survey widget / images load
		var a = document.querySelector( '.content-info-wrap > aside' );
		if ( a ) { new ResizeObserver( later ).observe( a ); }
	}
} )();
</script>
	<?php
} );

/**
 * Picture sizes asked for in page review, keyed by page address: a class on the page's first picture. Resident pages and
 * Our Story get a smaller one so the text moves up; Choosing a Community gets a full-width one.
 */
function ftj_sidebar_bridge_first_image_class() {
	if ( ! is_page() ) { return ''; }
	$uri = get_page_uri( get_queried_object_id() );
	if ( 0 === strpos( $uri, 'community/residents/meet-resident' ) ) { return 'ftj-img-65'; }
	$by_page = array( 'about-us/our-story' => 'ftj-img-50', 'living-options/overview/choosing-a-community' => 'ftj-img-full' );
	return isset( $by_page[ $uri ] ) ? $by_page[ $uri ] : '';
}
/* Review-only block (written by the page pipeline): editors see it, visitors never do. */
add_filter( 'render_block', function ( $content, $block ) {
	$class = isset( $block['attrs']['className'] ) ? (string) $block['attrs']['className'] : '';
	if ( false !== strpos( $class, 'ftj-review-note' ) && ! current_user_can( 'edit_pages' ) ) {
		return '';
	}
	return $content;
}, 10, 2 );

/**
 * Blog posts use the theme's default hero banner (Theme options -> Default Hero), not the post's own photo. The site has no
 * blog page set, so the theme's hero code asks for "the blog page's featured image" and gets the current post's instead; the
 * photos are mostly ~600px wide and look soft stretched across the banner. The post's photo stays its featured image for the
 * blog index cards (and shows in the body of the post). Only the hero partial is affected: the flag is on from the moment the
 * hero template part loads until the post loop starts.
 * Turn off with   add_filter( 'ftj_sidebar_bridge_default_post_hero', '__return_false' );
 */
add_action( 'get_template_part_partials/pod', function ( $slug, $name ) {
	if ( 'hero' === $name && is_singular( 'post' ) && apply_filters( 'ftj_sidebar_bridge_default_post_hero', true ) ) {
		$GLOBALS['ftj_in_post_hero'] = true;
	}
}, 10, 2 );
add_action( 'loop_start', function () { $GLOBALS['ftj_in_post_hero'] = false; } );
add_filter( 'post_thumbnail_id', function ( $id ) {
	return ! empty( $GLOBALS['ftj_in_post_hero'] ) ? 0 : $id;
} );

/**
 * Previous / Next post buttons at the top of the blog sidebar (single posts only). "Previous" is the older post, as in the
 * theme's own links under the post. Turn off with   add_filter( 'ftj_sidebar_bridge_post_nav', '__return_false' );
 */
add_action( 'dynamic_sidebar_before', function ( $index ) {
	if ( 'blog-sidebar' !== $index || ! is_singular( 'post' ) || ! apply_filters( 'ftj_sidebar_bridge_post_nav', true ) ) { return; }
	$prev = get_previous_post();
	$next = get_next_post();
	if ( ! $prev && ! $next ) { return; }
	echo '<div class="wp-block-buttons ftj-post-nav" style="display:flex;gap:10px;margin:0 0 24px;flex-wrap:wrap">';
	if ( $prev ) {
		echo '<div class="wp-block-button"><a class="wp-block-button__link wp-element-button" href="' . esc_url( get_permalink( $prev ) ) . '" title="' . esc_attr( get_the_title( $prev ) ) . '">&larr; Previous</a></div>';
	}
	if ( $next ) {
		echo '<div class="wp-block-button"><a class="wp-block-button__link wp-element-button" href="' . esc_url( get_permalink( $next ) ) . '" title="' . esc_attr( get_the_title( $next ) ) . '">Next &rarr;</a></div>';
	}
	echo '</div>';
} );


/**
 * Review aid: on an unpublished page or post, an editor sees every dollar amount big, bold and red. It is done in the
 * browser, so the saved content is never touched, and visitors and published pages never get it.
 * Turn off with   add_filter( 'ftj_sidebar_bridge_money_highlight', '__return_false' );
 */
add_action( 'wp_footer', function () {
	if ( ! is_singular() || ! current_user_can( 'edit_pages' ) ) { return; }
	if ( ! is_preview() && 'publish' === get_post_status() ) { return; }
	if ( ! apply_filters( 'ftj_sidebar_bridge_money_highlight', true ) ) { return; }
	?>
<style>.ftj-money{color:#d00 !important;background:#ffe9e9;font-weight:800 !important;font-size:1.6em;padding:0 .15em}</style>
<script id="ftj-money-js">
( function () {
	var money = /\$\s?\d+(,\d{3})*(\.\d+)?(\s?(million|billion)\b|[kKmM]\b)?/g;
	function mark() {
		var walker = document.createTreeWalker( document.body, NodeFilter.SHOW_TEXT ), found = [], n;
		while ( ( n = walker.nextNode() ) ) {
			money.lastIndex = 0;
			if ( money.test( n.nodeValue ) && ! n.parentNode.closest( 'script,style,textarea,#wpadminbar,.ftj-money' ) ) { found.push( n ); }
		}
		found.forEach( function ( node ) {
			var text = node.nodeValue, parts = document.createDocumentFragment(), at = 0, m;
			money.lastIndex = 0;
			while ( ( m = money.exec( text ) ) ) {
				parts.appendChild( document.createTextNode( text.slice( at, m.index ) ) );
				var el = document.createElement( 'mark' );
				el.className = 'ftj-money';
				el.textContent = m[ 0 ];
				parts.appendChild( el );
				at = m.index + m[ 0 ].length;
			}
			parts.appendChild( document.createTextNode( text.slice( at ) ) );
			node.parentNode.replaceChild( parts, node );
		} );
	}
	if ( document.readyState === 'complete' ) { mark(); } else { window.addEventListener( 'load', mark ); }
} )();
</script>
	<?php
}, 20 );


/**
 * Review aid: the old third-party widgets (quizzes, the affordability tool) often draw nothing on a local copy. On an
 * unpublished page an editor sees a labelled box where each one sits. Browser only; saved content is not touched.
 */
add_action( 'wp_footer', function () {
	if ( ! is_singular() || ! current_user_can( 'edit_pages' ) ) { return; }
	if ( ! is_preview() && 'publish' === get_post_status() ) { return; }
	?>
<style>.ftj-widget-note{border:2px dashed #b4ab7d;border-radius:12px;background:#f9f7ea;color:#6b6340;font-weight:600;text-align:center;padding:1.5em;margin:1.5em 0}</style>
<script id="ftj-widget-js">
( function () {
	document.querySelectorAll( '.ftj-roobrik' ).forEach( function ( box ) {
		var spot = box.querySelector( '[id^="rb_widget_"]' );
		var name = spot ? spot.id.replace( /^rb_widget_|_content$/g, '' ).replace( /_/g, ' ' ) : 'unknown';
		var note = document.createElement( 'div' );
		note.className = 'ftj-widget-note';
		note.textContent = 'Roobrik widget goes here: ' + name;
		box.parentNode.insertBefore( note, box );
		function check() { if ( spot && ( spot.querySelector( 'iframe' ) || spot.offsetHeight > 60 ) ) { note.style.display = 'none'; } }
		check();
		[ 1500, 4000, 9000 ].forEach( function ( ms ) { setTimeout( check, ms ); } );
	} );
}() );
</script>
	<?php
}, 20 );


/**
 * Let the pipeline choose a page's hero (the theme's "Hero Option" field) over REST.
 */
add_action( 'init', function () {
	foreach ( array( 'slider_or_featured_image', '_slider_or_featured_image' ) as $key ) {
		register_post_meta( 'page', $key, array(
			'type'          => 'string',
			'single'        => true,
			'show_in_rest'  => true,
			'auth_callback' => function () {
				return current_user_can( 'edit_pages' );
			},
		) );
	}
} );


/**
 * Video cards: every card the same size, beside the sidebar or below it.
 */
add_action( 'wp_head', function () {
	if ( ! is_singular() || false === strpos( (string) get_post_field( 'post_content', get_queried_object_id() ), 'ftj-video-cards' ) ) {
		return;
	}
	echo '<style>
.ftj-video-cards iframe{display:block;width:100%!important;height:auto!important;aspect-ratio:16/9}
.ftj-video-cards figure{margin:0}
.ftj-video-cards .wp-block-embed__wrapper{position:static;padding:0}
.ftj-video-cards .wp-block-embed__wrapper::before{display:none!important}
.ftj-video-cards .wp-block-column>.wp-block-group{height:100%;overflow:hidden}
.ftj-video-cards p{box-sizing:border-box;min-height:124px;margin:0;line-height:1.5}
@media(min-width:782px){.ftj-video-cards .wp-block-column{flex:0 0 395px!important;max-width:395px}}
</style>';
} );
