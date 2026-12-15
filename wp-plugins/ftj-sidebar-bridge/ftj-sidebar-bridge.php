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
			// top = above the theme's global sidebar boxes; bottom = below them; last = very last thing in the sidebar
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
		if ( ! in_array( $pos, array( 'top', 'bottom', 'last' ), true ) ) { $pos = 'top'; }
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
