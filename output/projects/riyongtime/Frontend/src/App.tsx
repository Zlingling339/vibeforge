import { useStore } from '@/store/useStore';
import { DashboardScreen } from '@/screens/DashboardScreen';
import { AddItemModal } from '@/components/AddItemModal';
import { ItemDetailModal } from '@/components/ItemDetailModal';
import { Toast } from '@/components/Toast';

function App() {
  const { activeModal, selectedItemId, toastMessage } = useStore();

  const selectedItem = useStore(state =>
    state.items.find(item => item.id === selectedItemId)
  );

  return (
    <div className="relative min-h-screen bg-gray-50">
      <DashboardScreen />

      {activeModal === 'ADD_ITEM' && <AddItemModal />}
      {activeModal === 'VIEW_ITEM' && selectedItem && <ItemDetailModal item={selectedItem} />}

      <Toast message={toastMessage} />
    </div>
  );
}

export default App;
