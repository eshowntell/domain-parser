( function ( wp ) {
	var el = wp.element.createElement;
	var InnerBlocks = wp.blockEditor.InnerBlocks;
	var useBlockProps = wp.blockEditor.useBlockProps;
	var InspectorControls = wp.blockEditor.InspectorControls;
	var SelectControl = wp.components.SelectControl;
	var PanelBody = wp.components.PanelBody;

	wp.blocks.registerBlockType( 'ftj/sidebar-content', {
		apiVersion: 3,
		title: 'Sidebar content',
		category: 'design',
		icon: 'align-pull-right',
		description: 'Everything inside is shown in the right-hand sidebar column, not here.',
		supports: { html: false },
		attributes: { position: { type: 'string', default: 'top' } },
		edit: function ( props0 ) {
			var props = useBlockProps( { style: { border: '2px dashed #77a423', padding: '12px', borderRadius: '8px' } } );
			return el( 'div', props,
				el( InspectorControls, null, el( PanelBody, { title: 'Sidebar position' }, el( SelectControl, {
					label: 'Where in the sidebar', value: props0.attributes.position,
					options: [ { label: 'Top (above the green and tan boxes)', value: 'top' }, { label: 'Bottom (below them)', value: 'bottom' }, { label: 'Very last', value: 'last' }, { label: 'Not in the sidebar: full width below the page (photo album)', value: 'below' } ],
					onChange: function ( v ) { props0.setAttributes( { position: v } ); } } ) ) ),
				el( 'p', { style: { margin: '0 0 8px', fontSize: '12px', color: '#347d25', fontWeight: '600' } },
					'Sidebar content (appears in the right-hand column on the page)' ),
				el( InnerBlocks )
			);
		},
		save: function () {
			return el( InnerBlocks.Content );
		}
	} );
} )( window.wp );
